"""app/rag/chunking.py 单测（阶段 7 / G7）。

切片是 RAG 的地基：切片错了，检索/评测全歪。真实签名 split_markdown(text)->list[str]，
按段落合并（非固定字符硬切）+ 标题前缀 + OVERLAP 重叠（G2 口径 400/60）。
"""
from __future__ import annotations


def test_strip_metadata_lines_and_keep_title(chunking):
    doc = """# 库存口径细则
doc_id: DOC-001
owner: u_ops_alice
category: inv

第1号细则：周转天数超过 20 天判定异常。"""
    chunks = chunking.split_markdown(doc)
    assert chunks, "至少切出一片"
    text = "\n".join(chunks)
    assert "owner:" not in text          # 隔离元数据不进语义索引
    assert "u_ops_alice" not in text
    assert "DOC-001" not in text         # doc_id 行也被剥（溯源走 store 元数据，不靠正文）
    assert chunks[0].startswith("# 库存口径细则")  # 标题前缀：块单独被检索到时仍可溯源
    assert "20 天" in text


def test_long_doc_splits_with_overlap(chunking):
    """超长按 CHUNK_SIZE 段落合并切分、相邻片有 OVERLAP 重叠（保跨片边界句）。"""
    # 每段一行、段间空行 → 每段独立成 para，触发 buf 超限切块
    paras = "\n\n".join(f"第{i}段内容ABCDEFGHIJ0123456789" for i in range(60))
    chunks = chunking.split_markdown(f"# 长文档\n{paras}")
    assert len(chunks) > 1
    for c in chunks:
        # 段落合并粒度会溢出上限一个段落（buf+p 超限才切），放宽到 1.5 倍
        assert len(c) <= chunking.CHUNK_SIZE * 1.5
    # overlap 铁证：上一块的尾部 60 字符必须原样出现在下一块开头
    prev_body = chunks[0].removeprefix("# 长文档\n")
    tail = prev_body[-chunking.OVERLAP:]
    assert chunks[1].removeprefix("# 长文档\n").startswith(tail), \
        "overlap 丢失：前片尾 60 字符应重现于后片开头"


def test_short_doc_single_chunk(chunking):
    """不超上限 → 单块，且保留段落顺序。"""
    chunks = chunking.split_markdown("# t\n\n第一段。\n\n第二段。")
    assert len(chunks) == 1
    assert chunks[0].index("第一段") < chunks[0].index("第二段")


def test_empty_text_returns_empty(chunking):
    assert chunking.split_markdown("") == []
    # 只有标题+元数据行、没有正文 → 无段落可切，返回空（标题不会凭空成块）
    assert chunking.split_markdown("# t\ndoc_id: D\nowner: u") == []
