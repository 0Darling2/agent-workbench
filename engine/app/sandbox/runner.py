"""沙箱执行器 · 阶段 6 / G6：在隔离子进程里渲染产物并回收校验。

职责：建临时工作目录 → 清洗环境 → 限时执行固定生成器 → 收产物（白名单+magic bytes+sha256）→ 清理。
入参：已校验的 spec dict。出参：{"ok":True,"files":[{kind,filename,bytes,sha256,data}]} 或结构化错误。
为什么用子进程而非线程：线程共享内存与解释器状态，出问题会拖垮 engine；
  子进程可被强杀、可清洗环境变量、可换工作目录——这三件事线程都做不到。

**诚实边界**：这是"进程级隔离"，不是容器级隔离。没有文件系统 jail、没有网络禁用、
  没有 cgroup 资源限制、没有降权。本机无 Docker（用户裁决：本地隔离子进程），
  故不声称容器级安全。做到了什么、没做什么，逐条见 docs/design/阶段6设计.md §2.1。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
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
    """当前沙箱状态（供 /internal/debug 端点与 harness 读取）。"""
    return {"mode": _fault["mode"], "timeoutSeconds": _TIMEOUT_SECONDS,
            "maxArtifactBytes": _MAX_ARTIFACT_BYTES}


def _clean_env(workdir: Path) -> dict:
    """构造沙箱环境变量：**白名单式**，只给渲染必需的几个。
    为什么白名单而非黑名单：黑名单漏一个就泄一个密钥；
      沙箱内脚本不需要任何 API key / DB 口令（数据已在 spec 里），所以一律不给。"""
    env = {
        "PYTHONUTF8": "1",            # 中文输出不因 GBK 炸（本机 PS5.1 老坑）
        "PYTHONIOENCODING": "utf-8",
        "TEMP": str(workdir),         # 临时文件也关进沙箱目录
        "TMP": str(workdir),
    }
    # Windows 上解释器启动需要 SystemRoot（缺了会报初始化失败）；这不是密钥，放行
    for key in ("SystemRoot", "SYSTEMROOT"):
        if os.environ.get(key):
            env[key] = os.environ[key]
    return env


def run(spec: dict) -> dict:
    """执行沙箱渲染。入参已校验 spec；出参成功含产物字节与 sha256，失败含结构化错误码。
    失败不抛异常：上层要把它转成模型可见消息（"生成失败，请收敛数据"），而不是崩掉整个 run。"""
    run_id = uuid.uuid4().hex[:12]
    workdir = _SANDBOX_ROOT / run_id
    workdir.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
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
        proc = subprocess.run(
            [sys.executable, "-I", str(target)],
            cwd=str(workdir), env=_clean_env(workdir),
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=_TIMEOUT_SECONDS,
        )
        elapsed = round((time.perf_counter() - started) * 1000, 1)
        if proc.returncode != 0:
            return {"ok": False, "error": "SANDBOX_RENDER_FAILED", "run_id": run_id,
                    "elapsedMs": elapsed,
                    "message": f"沙箱渲染失败（返回码 {proc.returncode}）：{(proc.stderr or '')[:_OUTPUT_CAP]}"}

        files = []
        for kind, magic in _MAGIC.items():
            path = workdir / f"report.{kind}"
            if not path.exists():
                continue
            data = path.read_bytes()
            if len(data) > _MAX_ARTIFACT_BYTES:
                return {"ok": False, "error": "ARTIFACT_TOO_LARGE", "run_id": run_id,
                        "message": f"{kind} 产物 {len(data)} 字节超过上限 {_MAX_ARTIFACT_BYTES}"}
            if not data.startswith(magic):
                # 文件头不符 = 内容与扩展名不一致，可能是伪装产物，直接拒收
                return {"ok": False, "error": "ARTIFACT_MAGIC_MISMATCH", "run_id": run_id,
                        "message": f"{kind} 文件头校验失败（期望 {magic!r}）"}
            files.append({"kind": kind, "filename": f"report.{kind}", "bytes": len(data),
                          "sha256": hashlib.sha256(data).hexdigest(), "data": data})
        if not files:
            return {"ok": False, "error": "SANDBOX_NO_OUTPUT", "run_id": run_id,
                    "message": "沙箱未产出任何白名单产物"}
        return {"ok": True, "run_id": run_id, "elapsedMs": elapsed, "files": files,
                "stdout": (proc.stdout or "")[:_OUTPUT_CAP]}
    except subprocess.TimeoutExpired:
        # 超时：subprocess 已杀子进程；这里只负责如实报告，engine 自身不受影响
        return {"ok": False, "error": "SANDBOX_TIMEOUT", "run_id": run_id,
                "elapsedMs": round((time.perf_counter() - started) * 1000, 1),
                "message": f"沙箱执行超过 {_TIMEOUT_SECONDS}s 已被强制终止（产物未生成）"}
    except Exception as exc:  # noqa: BLE001 - 任何意外都转结构化错误，不让 run 崩
        return {"ok": False, "error": "SANDBOX_ERROR", "run_id": run_id,
                "message": f"{type(exc).__name__}: {exc}"}
    finally:
        # 无论成败都清理临时目录：产物字节已读进内存，目录留着只会攒垃圾
        shutil.rmtree(workdir, ignore_errors=True)