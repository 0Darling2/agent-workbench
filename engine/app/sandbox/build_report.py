"""沙箱内执行的固定生成器 · 阶段 6 / G6。

**这个文件是被子进程执行的脚本，不是被 import 的模块。**
入参：当前工作目录下的 spec.json（已由 app/sandbox/spec.py 校验过）。
出参：当前工作目录下的 report.xlsx / report.pdf，并在 stdout 打一行 JSON 结果。

为什么固定脚本而非模型现写代码：见 docs/design/阶段6设计.md §2。
为什么不做任何网络/数据库访问：沙箱内没有密钥（runner 清洗过环境变量），
  这个脚本也**只需要数据**——所有事实都已由 agent 查好放进 spec，
  沙箱只做"渲染"这一件纯函数式的事，因此不需要任何外部权限。

依赖：openpyxl（Excel）、reportlab（PDF）。中文用 reportlab 内置 CID 字体 STSong-Light，
  不依赖系统 TTF——避免"换台机器就中文变方块"的坑。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


def build_xlsx(spec: dict, out: Path) -> None:
    """渲染 Excel。入参规格与输出路径；无返回（写文件）。
    结构：首个"概览"表放标题/参考日/摘要，其后每个带表格的小节一个 sheet。
    为什么数值保持数值类型：Excel 的价值在于可继续算（求和/排序），
      全存成文本会让下游没法用——这是"交付物可用"的一部分。"""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    overview = wb.active
    overview.title = "概览"
    overview.append(["报告标题", spec["title"]])
    overview.append(["参考日", spec.get("as_of", "")])
    overview.append(["摘要", spec.get("summary", "")])
    overview["A1"].font = Font(bold=True)
    overview.column_dimensions["A"].width = 16
    overview.column_dimensions["B"].width = 80
    overview["B3"].alignment = Alignment(wrap_text=True, vertical="top")

    used = {"概览"}
    for idx, sec in enumerate(spec.get("sections", []), start=1):
        table = sec.get("table")
        if not table or not table["columns"]:
            continue
        # sheet 名限 31 字符且不能重名/含非法字符——Excel 硬约束，这里统一清洗
        name = "".join(ch for ch in sec["heading"] if ch not in '[]:*?/\\')[:28] or f"表{idx}"
        base, n = name, 2
        while name in used:
            name = f"{base[:25]}_{n}"
            n += 1
        used.add(name)
        ws = wb.create_sheet(name)
        ws.append(table["columns"])
        for cell in ws[1]:
            cell.font = Font(bold=True)
        for row in table["rows"]:
            ws.append(row)  # 数值原样写入，保持可计算
        for ci in range(1, len(table["columns"]) + 1):
            ws.column_dimensions[get_column_letter(ci)].width = 18
    wb.save(out)


def build_pdf(spec: dict, out: Path) -> None:
    """渲染 PDF。入参规格与输出路径；无返回（写文件）。
    用 platypus 流式排版（标题/段落/表格自动分页），中文注册 CID 字体 STSong-Light。
    为什么不用 HTML→PDF：那条路要 weasyprint/GTK 等系统级依赖，
      在 Windows 上装不稳；reportlab 纯 wheel 即可，交付更可靠。"""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle("CNTitle", parent=styles["Title"], fontName="STSong-Light", fontSize=18, leading=24)
    h2 = ParagraphStyle("CNH2", parent=styles["Heading2"], fontName="STSong-Light", fontSize=13, leading=18, spaceBefore=10)
    body = ParagraphStyle("CNBody", parent=styles["BodyText"], fontName="STSong-Light", fontSize=10, leading=16)
    small = ParagraphStyle("CNSmall", parent=body, fontSize=8, leading=12, textColor=colors.grey)

    def esc(text: str) -> str:
        # Paragraph 走类 HTML 解析，必须转义 &<>，否则含这些字符的数据会让排版报错
        return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))

    story = [Paragraph(esc(spec["title"]), title_style)]
    if spec.get("as_of"):
        story.append(Paragraph(f"参考日：{esc(spec['as_of'])}", small))
    story.append(Spacer(1, 6 * mm))
    if spec.get("summary"):
        story.append(Paragraph(esc(spec["summary"]), body))
        story.append(Spacer(1, 4 * mm))

    for sec in spec.get("sections", []):
        story.append(Paragraph(esc(sec["heading"]), h2))
        if sec.get("body"):
            story.append(Paragraph(esc(sec["body"]), body))
        table = sec.get("table")
        if table and table["columns"]:
            data = [[Paragraph(esc(c), small) for c in table["columns"]]]
            data += [[Paragraph(esc(c), body) for c in row] for row in table["rows"]]
            t = Table(data, repeatRows=1, hAlign="LEFT")
            t.setStyle(TableStyle([
                ("FONTNAME", (0, 0), (-1, -1), "STSong-Light"),
                ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ]))
            story.append(Spacer(1, 2 * mm))
            story.append(t)
        story.append(Spacer(1, 3 * mm))

    if spec.get("footer"):
        story.append(Spacer(1, 4 * mm))
        story.append(Paragraph(esc(spec["footer"]), small))

    SimpleDocTemplate(str(out), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                      topMargin=18 * mm, bottomMargin=18 * mm,
                      title=spec["title"], author="OpsIntel agent-workbench").build(story)


def main() -> int:
    """脚本入口：读 spec.json → 渲染 → stdout 打一行 JSON（runner 只解析这一行）。
    返回码 0 成功；非 0 表示渲染失败，runner 会转成结构化错误而不是崩掉整个 run。"""
    spec = json.loads(Path("spec.json").read_text(encoding="utf-8"))
    made = []
    for kind in spec.get("kinds", ["xlsx", "pdf"]):
        out = Path(f"report.{kind}")
        if kind == "xlsx":
            build_xlsx(spec, out)
        else:
            build_pdf(spec, out)
        made.append({"kind": kind, "file": out.name, "bytes": out.stat().st_size})
    print(json.dumps({"ok": True, "files": made}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())