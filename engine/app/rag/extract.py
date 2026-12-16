# 文档解析器（阶段 8 / 文档摄入增强）。职责：把上传的原始字节（pptx/docx/pdf/纯文本）提取成可入库的纯文本。
# 为什么解析放 engine 不放 platform：Python 生态的文档解析库成熟轻量（python-pptx/python-docx/pypdf），
#   Java 侧对应物是 Apache POI 全家桶（几十 MB 依赖树）；且架构分工里 engine 本来就是"能力层"，
#   platform 只做网关转发原始字节（base64），不碰解析——两侧各干各的擅长事。
# 为什么信 magic bytes 不信扩展名：扩展名会说谎（.exe 改名 .pdf 就混进来了），文件头字节不会；
#   与阶段 6 沙箱产物校验同一纪律（ArtifactService 也是按 magic bytes 白名单收产物）。
# fail-loud 纪律：解析不出文本（扫描版 PDF/纯图片课件/坏文件）→ ExtractError 如实报错，
#   绝不把乱码静默灌进索引（G6"空壳报告一路绿灯"的教训在摄入侧的同款防线）。
from __future__ import annotations

import io
import zipfile
from pathlib import Path

# engine 侧纵深防御上限：platform multipart 已有 10MB 闸（application.yml），
# 这里再挡一道是给"绕过 platform 直打内部口"的调用方立规矩（内网口也不许无限大）。
MAX_UPLOAD_BYTES = 10 * 1024 * 1024

# 判型用的 magic bytes（文件头指纹）：
#   PK\x03\x04 = zip 容器（Office 2007+ 的 pptx/docx/xlsx 本质都是 zip 包）
#   %PDF-      = PDF 文件头（PDF 规范逐字要求）
_MAGIC_ZIP = b"PK\x03\x04"
_MAGIC_PDF = b"%PDF-"


class ExtractError(ValueError):
    """可解析性失败 = 调用方的错（业务 4xx），不是服务端崩了（5xx）。
    继承 ValueError：调用方可以按语义 catch；api.py 把它翻成 HTTPException(400, 原话)。"""


def extract_text(filename: str, raw: bytes) -> str:
    """入口：原始字节 → 可入库纯文本。
    入参：filename 只用来取标题行与报错话术（判型不看它，看字节）；raw = 文件原始字节。
    出参：带 "# <文件名主干>" 标题行的全文——切片器（chunking.py）认 "# " 首行并给每个 chunk
          加标题前缀，引用溯源与 md 语料同款；pptx/pdf 正文带【第N页】页码标记，
          学生能直接问"课件第 6 页讲了什么"，检索命中的块自带页码可回指。
    为什么统一出口是字符串而不是结构化对象：下游切片/嵌入/双索引全部只吃文本，
          解析器的职责到"干净文本"为止，不多做（单一职责，测试也好写）。"""
    if len(raw) > MAX_UPLOAD_BYTES:
        raise ExtractError(
            f"文件超过 {MAX_UPLOAD_BYTES // 1024 // 1024}MB 上限（实收 {len(raw)} 字节），请拆分或压缩后重传")
    if raw.startswith(_MAGIC_ZIP):
        return _extract_ooxml(filename, raw)
    if raw.startswith(_MAGIC_PDF):
        return _extract_pdf(filename, raw)
    return _extract_plain(filename, raw)


def _assemble(filename: str, body: str) -> str:
    """统一装配：标题行 + 空行 + 正文；正文空白 → 空壳报错（fail-loud）。
    为什么空文本必须报错而不是入 0 块：静默入库会让用户以为"传成功了"，
    检索永远不命中还查不出原因——宁可当场说清（G6 最低内容要求在摄入侧的同款）。"""
    if not body.strip():
        raise ExtractError(
            "没有提取到任何文本：可能是扫描版 PDF / 纯图片课件（当前不做 OCR），或文件已损坏")
    stem = Path(filename).stem or filename
    return f"# {stem}\n\n{body.strip()}"


def _extract_ooxml(filename: str, raw: bytes) -> str:
    """zip 容器分诊：按包内目录结构区分 pptx（ppt/）与 docx（word/）。
    为什么不用 python-pptx 直接试着开：错型文件它的报错话术面向开发者（PackageNotFoundError），
    先自己分诊能给用户说人话；xlsx（xl/）明确拒收——表格当语料检索效果差，不做假支持。"""
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            names = zf.namelist()
    except zipfile.BadZipFile:
        raise ExtractError("文件头是 zip 但包体损坏，无法解析（传输中断？请重传）") from None
    if any(n.startswith("ppt/") for n in names):
        return _assemble(filename, _pptx_body(raw))
    if any(n.startswith("word/") for n in names):
        return _assemble(filename, _docx_body(raw))
    if any(n.startswith("xl/") for n in names):
        raise ExtractError("暂不支持把 Excel 表格当语料入库（表格检索效果差，如实拒绝不做假支持）")
    raise ExtractError("zip 包不是认识的 Office 文档（pptx/docx），请检查文件是否完整")


def _pptx_body(raw: bytes) -> str:
    """课件 PPT → 每页一段：【第N页】+ 文本框 + 表格 + 演讲者备注。
    为什么备注也要提：老师课件的考点解释常写在备注区，只提页面正文会丢掉最值钱的部分。
    表格拍平成 " | " 分隔行：与语料 md 表格同款形态，切片器/jieba 都认。"""
    from pptx import Presentation  # 惰性导入：模块加载不为解析库付出启动成本

    prs = Presentation(io.BytesIO(raw))
    pages: list[str] = []
    for idx, slide in enumerate(prs.slides, 1):
        lines: list[str] = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                # 段落级取文本：text_frame.text 会把段落粘连，逐段取保住换行语义
                text = "\n".join(p.text for p in shape.text_frame.paragraphs if p.text.strip())
                if text.strip():
                    lines.append(text.strip())
            if getattr(shape, "has_table", False):
                for row in shape.table.rows:
                    lines.append(" | ".join(cell.text.strip() for cell in row.cells))
        if slide.has_notes_slide:
            notes = (slide.notes_slide.notes_text_frame.text or "").strip()
            if notes:
                lines.append(f"备注：{notes}")
        if lines:
            pages.append(f"【第{idx}页】\n" + "\n".join(lines))
    return "\n\n".join(pages)


def _docx_body(raw: bytes) -> str:
    """Word 讲义 → 段落 + 表格拍平。
    为什么没有【第N页】：docx 的页码是渲染期才定的（同一文件不同 Word 版本分页都不同），
    文件里根本没有"页"这个持久概念——如实不标，好过标一个会漂移的假页码。"""
    from docx import Document

    doc = Document(io.BytesIO(raw))
    parts = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            parts.append(" | ".join(cell.text.strip() for cell in row.cells))
    return "\n\n".join(parts)


def _extract_pdf(filename: str, raw: bytes) -> str:
    """PDF → 每页一段：【第N页】+ extract_text()。
    边界如实：扫描版 PDF 的"字"是图片像素，extract_text() 提出来是空——
    空页跳过、全空由 _assemble 报错，不假装支持 OCR（将来要加是独立决策）。"""
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(raw))
        pages: list[str] = []
        for idx, page in enumerate(reader.pages, 1):
            text = (page.extract_text() or "").strip()
            if text:
                pages.append(f"【第{idx}页】\n{text}")
    except Exception as exc:  # pypdf 对畸形 PDF 抛的异常类型多且深，统一翻成人话
        raise ExtractError(f"PDF 解析失败：{exc.__class__.__name__}（文件可能损坏或加密）") from None
    return _assemble(filename, "\n\n".join(pages))


def _extract_plain(filename: str, raw: bytes) -> str:
    """纯文本兜底：utf-8 严解 → gb18030 兜底 → 都失败如实报错。
    为什么要 gb18030 兜底：Windows 中文世界的记事本/教务系统导出件常是 GBK 系编码，
    只认 utf-8 会把最常见的学生文件拒之门外；gb18030 是 GBK 的超集，兜得住。
    控制字符闸：两个编码都"解得开"但满篇控制字符 = 其实是二进制（gb18030 几乎什么字节都收），
    按比例拦下，防乱码混进索引——启发式，阈值取 5%（正常文本控制字符≈0，只有换行制表）。"""
    for encoding in ("utf-8", "gb18030"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ExtractError("既不是 UTF-8/GB18030 文本，文件头也不是认识的格式（pptx/docx/pdf）——请确认文件类型")
    control = sum(1 for ch in text if ch < " " and ch not in "\r\n\t")
    if text and control / len(text) > 0.05:
        raise ExtractError("解码后控制字符占比异常，疑似把二进制文件当文本传了——请检查文件")
    return _assemble(filename, text)
