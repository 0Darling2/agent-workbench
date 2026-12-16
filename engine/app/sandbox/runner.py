"""沙箱执行器 · 阶段 6 / G6（档1 加固于 2026-12-16，裁决 m11381）。

职责：并发闸 → 建临时工作目录 → 清洗环境 → 资源墙（Windows Job Object）→
  限时执行固定生成器 → 收产物（白名单+magic bytes+PDF 动作扫描+sha256）→ 审计台账 → 清理。
入参：已校验的 spec dict。出参：{"ok":True,"files":[{kind,filename,bytes,sha256,data}]} 或结构化错误。
为什么用子进程而非线程：线程共享内存与解释器状态，出问题会拖垮 engine；
  子进程可被强杀、可清洗环境变量、可换工作目录——这三件事线程都做不到。

**诚实边界（保证矩阵，档位裁决 m11381=档1+档2）**：
  这个沙箱防的不是"恶意代码"（模型不写代码，红线），是"恶意数据"——
  提示注入塞进来的坏 spec 驱动固定脚本越界、或让产物攻击下游打开它的人。
  - dev 形态（本文件）：进程级隔离七条 + 档1 五项加固（公式注入中和在生成器 /
    PDF 动作字典扫描 / Job Object 内存墙512MB+进程墙8 / Semaphore(2) 并发闸 /
    audit.jsonl 审计台账）。仍是进程级，不声称容器级安全。
  - 部署形态（docker-compose engine 服务）：档2 容器级五行（no-new-privileges /
    cap_drop ALL / pids_limit / mem_limit / read_only）——沙箱子进程继承容器墙。
  每次运行实际用了哪档，审计台账 isolation 字段逐次可查，不吹超过实际。
  逐条设计与"明确不做"清单见 docs/design/阶段6设计.md §2。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

# 沙箱根目录放 engine/.sandbox（已 gitignore）：产物是临时中间态，不进版本库
_SANDBOX_ROOT = Path(__file__).resolve().parents[2] / ".sandbox"
_GENERATOR = Path(__file__).resolve().parent / "build_report.py"

_TIMEOUT_SECONDS = 30      # 渲染一份报告正常 1-3s；30s 足够宽松，超过即认定卡死
_OUTPUT_CAP = 4000         # stdout/stderr 截断上限，防日志炸内存
_MAX_ARTIFACT_BYTES = 20 * 1024 * 1024   # 单产物 20MB 上限：报告不该更大，超了说明数据失控

# 产物白名单 + magic bytes：只认这两种文件，且内容必须真的是该格式
# （扩展名可以伪造，文件头不行——这是"过校验"的第一道硬证据）
_MAGIC = {
    "xlsx": b"PK\x03\x04",   # xlsx 本质是 zip
    "pdf": b"%PDF-",
}

# 档1.2 PDF 动作字典扫描：成品字节里出现任何一个即拒收。
# 打的是"产物攻击下游人"：恶意 spec 若能驱动生成器嵌 /JS（打开即执行脚本）或
# /Launch（拉起外部程序），交付物就变成投给审批者/下载者的饵。reportlab 正常
# 产物不含这些记号（内容流是 Flate 压缩的，spec 文本不会以裸 ASCII 出现），
# 这是纵深第二道（第一道=生成器只渲染受控字段）。
_PDF_BAD_TOKENS = (b"/JS", b"/JavaScript", b"/OpenAction", b"/Launch", b"/EmbeddedFile")

# 档1.4 并发闸：同一时刻最多 2 个渲染子进程。
# 为什么 2：渲染 1-3s 属秒级任务，2 路并行已够演示/日常；再多是并行 build
# 打满 CPU/内存的信号。超额**不排队**——立即返回结构化 SANDBOX_BUSY，
# 让模型侧如实告知"稍后重试"，排队会让前台 SSE 无声卡住（更糟的体验）。
_GATE_MAX = 2
_GATE = threading.Semaphore(_GATE_MAX)

# 档1.3 Job Object 资源墙参数（仅 Windows dev 形态；部署形态由 compose 的
# mem_limit/pids_limit 兜底——每种形态自动用上能拿到的最强隔离）
_JOB_MEM_LIMIT = 512 * 1024 * 1024   # 渲染子进程内存上限 512MB（openpyxl 峰值远低于此）
_JOB_PROC_LIMIT = 8                  # 子进程树最多 8 个进程（固定脚本不 fork，8 已极宽）

# 故障注入（G6 断言5 用）：none 正常 / timeout 让沙箱跑一个死循环脚本，验证超时强杀
_fault = {"mode": "none"}


def set_fault(mode: str) -> dict:
    """设置沙箱故障模式。入参 none|timeout；出参当前状态。
    为什么需要：G6 要求"沙箱防护可演示"，不能只写在文档里——
      注入超时后必须真看到子进程被杀、engine 不崩、返回结构化错误。"""
    if mode not in ("none", "timeout"):
        raise ValueError(f"未知沙箱故障模式 {mode}")
    _fault["mode"] = mode
    return status()


def status() -> dict:
    """当前沙箱状态（供 /internal/debug 端点与 harness 读取）。
    档1 后新增 concurrencyLimit/auditFile 字段：保证矩阵对外可查，不藏在文档里。"""
    return {"mode": _fault["mode"], "timeoutSeconds": _TIMEOUT_SECONDS,
            "maxArtifactBytes": _MAX_ARTIFACT_BYTES,
            "concurrencyLimit": _GATE_MAX,
            "pdfActionScan": True,
            "auditFile": str(_SANDBOX_ROOT / "audit.jsonl")}


def _clean_env(workdir: Path) -> dict:
    """构造沙箱环境变量：**白名单式**，只给渲染必需的几个。
    为什么白名单而非黑名单：黑名单漏一个就泄一个密钥；
      沙箱内脚本不需要任何 API key / DB 口令（数据已在 spec 里），所以一律不给。"""
    env = {
        "PYTHONUTF8": "1",            # 中文输出不因 GBK 炸（本机 PS5.1 老坑）
        "PYTHONIOENCODING": "utf-8",
        "TEMP": str(workdir),         # 临时文件也关进沙箱目录
        "TMP": str(workdir),
        # 档1.3 配套：openpyxl 会连带 import numpy→OpenBLAS（实测 84 个 numpy 模块），
        # OpenBLAS 按 CPU 核数预留每线程大缓冲区，多核机器上直接撞 512MB 内存墙
        # （pytest 实测"Memory allocation still failed after 10 retries"）。
        # 渲染本来就单线程，限 1 无性能损失，还顺带防线程爆炸（与进程墙同向）。
        "OPENBLAS_NUM_THREADS": "1",
        "OMP_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
    }
    # Windows 上解释器启动需要 SystemRoot（缺了会报初始化失败）；这不是密钥，放行
    for key in ("SystemRoot", "SYSTEMROOT"):
        if os.environ.get(key):
            env[key] = os.environ[key]
    return env


def _pdf_action_scan(data: bytes) -> bytes | None:
    """档1.2：扫描 PDF 成品字节里的动作字典记号。出参=命中的记号（None=干净）。
    只扫裸 ASCII 记号：PDF 内容流是 Flate 压缩的，正常渲染产物不会误报；
    命中即说明有未压缩的动作字典被写进了文件结构——宁可拒收也不交付可疑产物。"""
    for token in _PDF_BAD_TOKENS:
        if token in data:
            return token
    return None


class _JobWall:
    """档1.3 Windows Job Object 资源墙（ctypes 纯标准库，零新依赖）。

    为什么需要：dev 形态此前只有时间墙（30s 强杀），没有内存墙与进程墙——
      坏 spec 驱动渲染进程吃爆内存同样能拖垮整机。
    为什么 Windows 专属：Job Object 是 Windows API；部署形态是 Linux 容器，
      由档2 的 mem_limit/pids_limit 兜底。非 Windows / 创建失败时**静默降级**，
      实际用没用上记录在审计台账 isolation.jobObject（诚实边界逐次可查）。
    三道限制：
      - JOB_OBJECT_LIMIT_PROCESS_MEMORY：单进程内存 512MB 上限；
      - JOB_OBJECT_LIMIT_ACTIVE_PROCESS：作业内活跃进程数 ≤8；
      - JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE：作业句柄关闭即杀全组——
        超时强杀后若子进程还留了孙进程，这里补一刀。
    """

    def __init__(self) -> None:
        self.handle = None
        self.reason: str | None = "non-windows"   # 未启用原因（None=已启用）
        self._k32 = None
        if sys.platform != "win32":
            return
        try:
            import ctypes
            from ctypes import wintypes

            # 结构体布局照 winnt.h（64 位对齐）；字段名保持英文原名便于对照文档
            class _BASIC(ctypes.Structure):
                _fields_ = [
                    ("PerProcessUserTimeLimit", ctypes.c_int64),
                    ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD),
                ]

            class _IO(ctypes.Structure):
                _fields_ = [(name, ctypes.c_uint64) for name in (
                    "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                    "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

            class _EXTENDED(ctypes.Structure):
                _fields_ = [
                    ("Basic", _BASIC),
                    ("Io", _IO),
                    ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t),
                ]

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateJobObjectW.restype = wintypes.HANDLE
            k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
            handle = k32.CreateJobObjectW(None, None)
            if not handle:
                self.reason = f"CreateJobObjectW 失败 errno={ctypes.get_last_error()}"
                return
            info = _EXTENDED()
            info.Basic.LimitFlags = 0x2000 | 0x0100 | 0x0008   # KILL_ON_JOB_CLOSE | PROCESS_MEMORY | ACTIVE_PROCESS
            info.Basic.ActiveProcessLimit = _JOB_PROC_LIMIT
            info.ProcessMemoryLimit = _JOB_MEM_LIMIT
            k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int,
                                                    ctypes.c_void_p, wintypes.DWORD]
            if not k32.SetInformationJobObject(handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
                # 9 = JobObjectExtendedLimitInformation
                k32.CloseHandle(handle)
                self.reason = f"SetInformationJobObject 失败 errno={ctypes.get_last_error()}"
                return
            self.handle, self._k32 = handle, k32
            self.reason = None
        except Exception as exc:  # noqa: BLE001 - 墙建不起来不拦渲染，降级如实记录
            self.handle = None
            self.reason = f"{type(exc).__name__}: {exc}"

    def attach(self, proc: subprocess.Popen) -> bool:
        """把已启动的子进程挂进作业。返回是否成功（失败=降级，不阻断渲染）。
        挂接发生在 Popen 之后、communicate 之前：存在毫秒级窗口子进程可先 spawn——
        固定脚本不 spawn 子进程，此窗口对本威胁模型（恶意数据）无实义，如实记录不掩饰。"""
        if self.handle is None:
            return False
        try:
            # proc._handle 是 CPython Windows 实现细节（3.8-3.13 稳定存在）；
            # 用它免去 OpenProcess 再开一次进程句柄
            return bool(self._k32.AssignProcessToJobObject(self.handle, int(proc._handle)))
        except Exception:
            return False

    def close(self) -> None:
        """关闭作业句柄。KILL_ON_JOB_CLOSE 生效：作业内任何残留进程一并被杀。"""
        if self.handle is not None:
            try:
                self._k32.CloseHandle(self.handle)
            except Exception:
                pass
            self.handle = None


def _audit(record: dict) -> None:
    """档1.5 审计台账：append-only JSONL，每次真实运行一行（busy 拒绝不算运行，不记）。
    字段=runId/ts/specSha256/ok/error/elapsedMs/isolation/files(kind,bytes,sha256)。
    为什么 best-effort：台账写失败不该阻断交付（与计费 fail-open 同一哲学），
    但失败会打 stderr 留痕——账本坏了要看得见。"""
    try:
        _SANDBOX_ROOT.mkdir(parents=True, exist_ok=True)
        with (_SANDBOX_ROOT / "audit.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception as exc:  # noqa: BLE001
        print(f"[sandbox-audit] 台账写入失败：{type(exc).__name__}: {exc}", file=sys.stderr)


def run(spec: dict) -> dict:
    """执行沙箱渲染。入参已校验 spec；出参成功含产物字节与 sha256，失败含结构化错误码。
    失败不抛异常：上层要把它转成模型可见消息（"生成失败，请收敛数据"），而不是崩掉整个 run。
    档1 后主流程=并发闸 → _execute（真渲染）→ 审计台账 → 返回。"""
    run_id = uuid.uuid4().hex[:12]
    # spec 规范化后再哈希：键序不同不影响指纹，台账里可对账"哪份数据出的哪份产物"
    spec_sha = hashlib.sha256(
        json.dumps(spec, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()

    if not _GATE.acquire(blocking=False):
        # 档1.4：超额立即结构化拒绝，不排队（理由见 _GATE 定义处注释）
        return {"ok": False, "error": "SANDBOX_BUSY", "run_id": run_id,
                "message": f"沙箱并发渲染已达上限（{_GATE_MAX} 路），请稍后重试"}

    started = time.perf_counter()
    try:
        result, isolation = _execute(spec, run_id, started)
    finally:
        _GATE.release()

    _audit({"runId": run_id,
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "specSha256": spec_sha,
            "ok": bool(result.get("ok")),
            "error": None if result.get("ok") else result.get("error"),
            "elapsedMs": result.get("elapsedMs"),
            "isolation": isolation,
            "files": [{"kind": f["kind"], "bytes": f["bytes"], "sha256": f["sha256"]}
                      for f in result.get("files", [])]})
    return result


def _execute(spec: dict, run_id: str, started: float) -> tuple[dict, dict]:
    """真渲染（原 run 主体）。出参 (结构化结果, isolation 台账字段)。
    拆成独立函数是为了让 run() 保持"闸→渲染→记账"的直线可读性。"""
    workdir = _SANDBOX_ROOT / run_id
    workdir.mkdir(parents=True, exist_ok=True)
    wall = _JobWall()
    job_attached = False
    isolation = {"level": "process", "jobObject": False, "jobReason": wall.reason,
                 "gate": _GATE_MAX, "platform": sys.platform}
    try:
        (workdir / "spec.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")

        if _fault["mode"] == "timeout":
            # 注入：换一个死循环脚本，验证超时强杀真的生效（不碰真生成器）
            script = workdir / "hang.py"
            script.write_text("import time\nwhile True:\n    time.sleep(1)\n", encoding="utf-8")
            target = script
        else:
            target = _GENERATOR

        # -I：忽略用户 site-packages 与 PYTHON* 环境变量，避免意外加载用户环境
        # 档1.3 起用 Popen 而非 subprocess.run：拿到进程句柄才能挂 Job Object 资源墙
        proc = subprocess.Popen(
            [sys.executable, "-I", str(target)],
            cwd=str(workdir), env=_clean_env(workdir),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace",
        )
        job_attached = wall.attach(proc)
        isolation["jobObject"] = job_attached
        try:
            stdout, stderr = proc.communicate(timeout=_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            # 超时：先杀本进程，wall.close() 的 KILL_ON_JOB_CLOSE 再清残留孙进程
            proc.kill()
            proc.communicate()
            result = {"ok": False, "error": "SANDBOX_TIMEOUT", "run_id": run_id,
                      "elapsedMs": round((time.perf_counter() - started) * 1000, 1),
                      "message": f"沙箱执行超过 {_TIMEOUT_SECONDS}s 已被强制终止（产物未生成）"}
            return result, isolation

        elapsed = round((time.perf_counter() - started) * 1000, 1)
        if proc.returncode != 0:
            result = {"ok": False, "error": "SANDBOX_RENDER_FAILED", "run_id": run_id,
                      "elapsedMs": elapsed,
                      "message": f"沙箱渲染失败（返回码 {proc.returncode}）：{(stderr or '')[:_OUTPUT_CAP]}"}
            return result, isolation

        files = []
        for kind, magic in _MAGIC.items():
            path = workdir / f"report.{kind}"
            if not path.exists():
                continue
            data = path.read_bytes()
            if len(data) > _MAX_ARTIFACT_BYTES:
                return ({"ok": False, "error": "ARTIFACT_TOO_LARGE", "run_id": run_id,
                         "elapsedMs": elapsed,
                         "message": f"{kind} 产物 {len(data)} 字节超过上限 {_MAX_ARTIFACT_BYTES}"},
                        isolation)
            if not data.startswith(magic):
                # 文件头不符 = 内容与扩展名不一致，可能是伪装产物，直接拒收
                return ({"ok": False, "error": "ARTIFACT_MAGIC_MISMATCH", "run_id": run_id,
                         "elapsedMs": elapsed,
                         "message": f"{kind} 文件头校验失败（期望 {magic!r}）"}, isolation)
            if kind == "pdf":
                bad = _pdf_action_scan(data)
                if bad is not None:
                    # 档1.2：成品 PDF 带动作字典 = 可能"打开即执行"，拒收不交付
                    return ({"ok": False, "error": "ARTIFACT_PDF_ACTION", "run_id": run_id,
                             "elapsedMs": elapsed,
                             "message": f"PDF 产物含可疑动作记号 {bad.decode()}，已拒收"}, isolation)
            files.append({"kind": kind, "filename": f"report.{kind}", "bytes": len(data),
                          "sha256": hashlib.sha256(data).hexdigest(), "data": data})
        if not files:
            return ({"ok": False, "error": "SANDBOX_NO_OUTPUT", "run_id": run_id,
                     "elapsedMs": elapsed,
                     "message": "沙箱未产出任何白名单产物"}, isolation)
        return ({"ok": True, "run_id": run_id, "elapsedMs": elapsed, "files": files,
                 "stdout": (stdout or "")[:_OUTPUT_CAP]}, isolation)
    except Exception as exc:  # noqa: BLE001 - 任何意外都转结构化错误，不让 run 崩
        return ({"ok": False, "error": "SANDBOX_ERROR", "run_id": run_id,
                 "elapsedMs": round((time.perf_counter() - started) * 1000, 1),
                 "message": f"{type(exc).__name__}: {exc}"}, isolation)
    finally:
        # 关作业（KILL_ON_JOB_CLOSE 补刀残留进程）+ 清理临时目录：
        # 产物字节已读进内存，目录留着只会攒垃圾；audit.jsonl 在根目录不受影响
        wall.close()
        shutil.rmtree(workdir, ignore_errors=True)
