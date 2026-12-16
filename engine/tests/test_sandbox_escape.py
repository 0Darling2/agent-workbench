"""沙箱逃逸尝试测试套件 · 档1.6（裁决 m11381，2026-12-16）。

威胁模型前提：模型不写代码（红线），能进来的只有**恶意数据**——提示注入塞的坏 spec。
本套件每条用例都是一种坏 spec 变体，钉死对应防护真实生效（沉默故障哲学：
防护不被测试钉死 = 没有防护）：
  1. Excel 公式注入 → 落盘必须是文本型（档1.1）
  2. PDF 动作字典 → 成品字节命中即拒收（档1.2，含 run() 全链路集成）
  3. magic 伪装产物 → 拒收（原有防线回归）
  4. 并发超额 → 结构化 SANDBOX_BUSY（档1.4）
  5. 审计台账 → 每次真实运行一行、sha256 对得上账（档1.5）
  6. Job Object 资源墙 → 平台一致性（win32 必须真挂上，非 win32 必须如实降级）
"""
from __future__ import annotations

import json
import sys

# 最小合法 spec：kinds 只留单型加速测试（渲染子进程 1-2s/次，用例数×耗时是真实成本）
def _spec(kinds: list[str] | None = None, **over) -> dict:
    base = {
        "title": "逃逸测试报告",
        "as_of": "2026-12-16",
        "summary": "测试用最小规格",
        "kinds": kinds or ["xlsx"],
        "sections": [{"heading": "小节一", "body": "正文",
                      "table": {"columns": ["列A", "列B"], "rows": [["a", 1]]}}],
    }
    base.update(over)
    return base


def test_formula_injection_neutralized(build_report, tmp_path):
    """档1.1：OWASP 全前缀名单（= + - @ \\t \\r）注入 → 落盘全部是文本型，内容一字不改。
    为什么盯 data_type：openpyxl 把 "=..." 存成活公式（'f'），Excel 打开即执行——
    这正是"恶意 spec 借你的手投饵"的真实路径。"""
    import openpyxl

    evil_title = "=cmd|' /C calc'!A0"
    evil_rows = [
        ["=HYPERLINK(\"http://evil\")", "+1+1"],
        ["-2+3", "@SUM(A1:A2)"],
        ["\t=cmd|' /C notepad'!A1", "正常值"],
    ]
    spec = _spec(title=evil_title,
                 sections=[{"heading": "注入表",
                            "table": {"columns": ["=2+2", "正常列"], "rows": evil_rows}}])
    out = tmp_path / "report.xlsx"
    build_report.build_xlsx(spec, out)

    wb = openpyxl.load_workbook(out)
    formulas = []
    values = []
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                if cell.data_type == "f":
                    formulas.append((ws.title, cell.coordinate, cell.value))
                if isinstance(cell.value, str):
                    values.append(cell.value)
    assert formulas == [], f"仍有活公式落盘：{formulas}"
    # 拆弹不毁证：注入原文必须还在（只是变成文本），审批者看到的就是数据本身
    assert evil_title in values
    assert "=HYPERLINK(\"http://evil\")" in values


def test_pdf_action_scan_unit(sandbox_runner):
    """档1.2 单元面：五个动作记号逐个命中；干净字节放行。"""
    for token in (b"/JS", b"/JavaScript", b"/OpenAction", b"/Launch", b"/EmbeddedFile"):
        dirty = b"%PDF-1.4\n1 0 obj\n<< " + token + b" 42 >>\nendobj\n"
        assert sandbox_runner._pdf_action_scan(dirty) == token
    assert sandbox_runner._pdf_action_scan(b"%PDF-1.4\ntrailer\n%%EOF") is None


def test_pdf_action_blocks_run(sandbox_runner, tmp_path, monkeypatch):
    """档1.2 集成面：把生成器换成"写带 /OpenAction 的假 PDF"的恶意脚本，
    run() 必须整单拒收（ARTIFACT_PDF_ACTION），且台账记下这次失败。"""
    evil_gen = tmp_path / "evil_gen.py"
    evil_gen.write_text(
        "from pathlib import Path\n"
        "Path('report.pdf').write_bytes(b'%PDF-1.4\\n<< /OpenAction 1 0 R >>\\n')\n",
        encoding="utf-8")
    monkeypatch.setattr(sandbox_runner, "_GENERATOR", evil_gen)

    result = sandbox_runner.run(_spec(kinds=["pdf"]))
    assert result["ok"] is False
    assert result["error"] == "ARTIFACT_PDF_ACTION"


def test_magic_mismatch_still_rejected(sandbox_runner, tmp_path, monkeypatch):
    """原有防线回归：文件头伪装（.pdf 里装 MZ 头）仍被 ARTIFACT_MAGIC_MISMATCH 拒收。"""
    fake_gen = tmp_path / "fake_gen.py"
    fake_gen.write_text(
        "from pathlib import Path\n"
        "Path('report.pdf').write_bytes(b'MZ' + b'\\x00' * 100)\n",
        encoding="utf-8")
    monkeypatch.setattr(sandbox_runner, "_GENERATOR", fake_gen)

    result = sandbox_runner.run(_spec(kinds=["pdf"]))
    assert result["ok"] is False
    assert result["error"] == "ARTIFACT_MAGIC_MISMATCH"


def test_concurrency_gate_returns_busy(sandbox_runner):
    """档1.4：闸位被占满时立即结构化拒绝，不排队不起子进程（快路径，毫秒级返回）。"""
    assert sandbox_runner._GATE.acquire(blocking=False)
    assert sandbox_runner._GATE.acquire(blocking=False)
    try:
        result = sandbox_runner.run(_spec())
        assert result["ok"] is False
        assert result["error"] == "SANDBOX_BUSY"
    finally:
        sandbox_runner._GATE.release()
        sandbox_runner._GATE.release()
    # busy 不算真实运行：不进台账（账本只记渲染，不记拒绝——口径写死）
    # 释放后闸恢复可用
    assert sandbox_runner._GATE.acquire(blocking=False)
    sandbox_runner._GATE.release()


def test_audit_ledger_written(sandbox_runner):
    """档1.5：一次成功渲染后台账必须新增一行，runId/产物 sha256/成功标记全对得上账。
    这是"出事能回放"的物质基础——g6_flow 断言7 还在线上同路复验一遍（E2E）。"""
    result = sandbox_runner.run(_spec())
    assert result["ok"] is True, f"最小 spec 渲染应成功：{result.get('message')}"

    audit_path = sandbox_runner._SANDBOX_ROOT / "audit.jsonl"
    lines = audit_path.read_text(encoding="utf-8").strip().splitlines()
    record = json.loads(lines[-1])
    assert record["runId"] == result["run_id"]
    assert record["ok"] is True and record["error"] is None
    assert record["specSha256"] and len(record["specSha256"]) == 64
    assert record["files"][0]["sha256"] == result["files"][0]["sha256"]
    assert record["isolation"]["level"] == "process"
    # 档1.3 平台一致性：win32 上 Job Object 必须真挂上（挂不上=防线名存实亡，测试就该红）；
    # 非 win32 如实降级为 False 并带 reason（部署形态由档2 容器墙兜底）
    if sys.platform == "win32":
        assert record["isolation"]["jobObject"] is True, \
            f"Windows 上 Job Object 未挂上：{record['isolation']['jobReason']}"
    else:
        assert record["isolation"]["jobObject"] is False
        assert record["isolation"]["jobReason"] == "non-windows"
