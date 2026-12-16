# 文档解析器单测（阶段 8）。打的是"沉默故障"：解析器不炸但提错/提空/乱码入库，
# 下游检索永远不命中还查不出原因——所以每个格式都要断言"提出来的字逐字对得上"。
# 测试文件全部在内存里现造（python-pptx/docx、reportlab、openpyxl 都是既有依赖），不落盘不依赖外部样本。
import io

import pytest


def _pptx_bytes(with_text: bool = True) -> bytes:
    """现造一个两页课件：第 1 页文本框两行，第 2 页表格 + 演讲者备注。"""
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    blank = prs.slide_layouts[6]
    s1 = prs.slides.add_slide(blank)
    if with_text:
        box = s1.shapes.add_textbox(Inches(1), Inches(1), Inches(6), Inches(2)).text_frame
        box.text = "软件危机的定义"
        box.add_paragraph().text = "1968 年 NATO 会议提出"
    s2 = prs.slides.add_slide(blank)
    if with_text:
        table = s2.shapes.add_table(2, 2, Inches(1), Inches(1), Inches(5), Inches(2)).table
        table.cell(0, 0).text = "阶段"
        table.cell(0, 1).text = "产物"
        table.cell(1, 0).text = "需求"
        table.cell(1, 1).text = "规格说明书"
        s2.notes_slide.notes_text_frame.text = "考点：需求阶段产物必考"
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def _docx_bytes() -> bytes:
    from docx import Document

    doc = Document()
    doc.add_paragraph("第一章 课程安排")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "周次"
    table.cell(0, 1).text = "内容"
    table.cell(1, 0).text = "第 3 周"
    table.cell(1, 1).text = "需求工程"
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _pdf_bytes() -> bytes:
    """两页英文 PDF：中文 CID 字体的抽取保真度随阅读器而异，单测用英文钉行为，
    中文路径由 pptx/docx 用例覆盖（XML 存字，抽取无损）。"""
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(72, 700, "hello page one")
    c.showPage()
    c.drawString(72, 700, "goodbye page two")
    c.showPage()
    c.save()
    return buf.getvalue()


def _xlsx_bytes() -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    wb.active["A1"] = "表格"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------- pptx ----------

def test_pptx_pages_table_notes(extract):
    """课件主路径：标题行 + 页码标记 + 表格拍平 + 备注都要在（备注常是考点所在，丢了=沉默故障）。"""
    text = extract.extract_text("软件工程第1讲.pptx", _pptx_bytes())
    assert text.startswith("# 软件工程第1讲\n\n")      # 切片器认的标题行
    assert "【第1页】" in text and "【第2页】" in text   # 页码标记（支撑"第N页讲了什么"）
    assert "软件危机的定义" in text and "1968 年 NATO 会议提出" in text
    assert "阶段 | 产物" in text                        # 表格拍平成 " | " 行
    assert "备注：考点：需求阶段产物必考" in text         # 演讲者备注不丢


def test_pptx_empty_deck_fail_loud(extract):
    """纯图片课件（无任何文本框内容）：必须空壳报错，不许静默入 0 块假装成功。"""
    with pytest.raises(extract.ExtractError, match="没有提取到任何文本"):
        extract.extract_text("纯图课件.pptx", _pptx_bytes(with_text=False))


# ---------- docx / pdf ----------

def test_docx_paragraphs_and_table(extract):
    text = extract.extract_text("课程大纲.docx", _docx_bytes())
    assert text.startswith("# 课程大纲")
    assert "第一章 课程安排" in text
    assert "第 3 周 | 需求工程" in text


def test_pdf_page_markers(extract):
    text = extract.extract_text("handout.pdf", _pdf_bytes())
    assert "【第1页】" in text and "hello page one" in text
    assert "【第2页】" in text and "goodbye page two" in text


# ---------- 纯文本与编码 ----------

def test_plain_utf8_passthrough(extract):
    text = extract.extract_text("制度.md", "# 标题\n\n正文内容".encode("utf-8"))
    assert "正文内容" in text


def test_plain_gb18030_fallback(extract):
    """Windows 中文世界常见 GBK 系讲义：utf-8 解不开要兜到 gb18030，不能拒之门外。"""
    raw = "课程讲义：软件过程模型".encode("gb18030")
    text = extract.extract_text("讲义.txt", raw)
    assert "软件过程模型" in text


def test_binary_garbage_rejected(extract):
    """既非文本又非认识的文件头：如实报错（旧版 DocController 会把这种字节当 UTF-8 硬解成乱码入库）。"""
    with pytest.raises(extract.ExtractError):
        extract.extract_text("game.exe", bytes(range(200, 256)) * 10)


def test_control_char_heuristic(extract):
    """解得开但满篇控制字符 = 伪装成文本的二进制：比例闸拦下（gb18030 几乎什么字节都收，必须有这道闸）。"""
    raw = b"\x01\x02\x03\x04" * 100 + b"ok"
    with pytest.raises(extract.ExtractError, match="控制字符"):
        extract.extract_text("fake.txt", raw)


# ---------- 容器分诊与上限 ----------

def test_xlsx_refused_honestly(extract):
    """Excel 当语料明确拒收：话术要说清"不支持"而不是含糊报错（不做假支持）。"""
    with pytest.raises(extract.ExtractError, match="Excel"):
        extract.extract_text("库存.xlsx", _xlsx_bytes())


def test_corrupt_zip_rejected(extract):
    with pytest.raises(extract.ExtractError, match="损坏"):
        extract.extract_text("broken.pptx", b"PK\x03\x04" + b"\x00" * 50)


def test_oversize_rejected(extract):
    with pytest.raises(extract.ExtractError, match="上限"):
        extract.extract_text("huge.pdf", b"%PDF-" + b"\x00" * (extract.MAX_UPLOAD_BYTES + 1))
