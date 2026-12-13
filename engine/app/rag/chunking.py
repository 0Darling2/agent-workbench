# 切片器（阶段 2 / G2）。职责：把 markdown 正文切成带重叠的语义块。
# 为什么按段落合并而不是固定字符硬切：中文制度文档以句群为语义单位，硬切会把"阈值数字"
# 和它的判定条件切到两块里，检索命中半句→faithfulness 判分必挂。
# 为什么留 overlap：跨块边界的问句（"超过多少天且低于水位"）需要两块都含边界句才能答全。
CHUNK_SIZE = 400   # 单块上限字符数：embedding 模型语义聚焦区间，太大稀释相似度
OVERLAP = 60       # 相邻块重叠字符数：保边界句完整


def split_markdown(text: str) -> list[str]:
    """入参：markdown 全文；出参：块列表（每块自带标题前缀，检索结果可溯源到文档小节）。"""
    lines = text.splitlines()
    title = next((ln for ln in lines if ln.startswith("# ")), "")
    # 去掉 frontmatter 行（doc_id/owner/category）：它们是隔离元数据，不该进语义索引。
    # 注意必须保留空行（G7 单测抓到的 bug：旧版 `if ln and ...` 把空行滤掉，
    # 导致 split("\n\n") 永远切不出段落 → CHUNK_SIZE/OVERLAP 全是死代码，整篇恒一块）。
    body = "\n".join(
        ln for ln in lines
        if not ln.startswith("# ")
        and not ln.startswith(("doc_id:", "owner:", "category:"))
    )
    paras = [p.strip() for p in body.split("\n\n") if p.strip()]
    chunks: list[str] = []
    buf = ""
    for p in paras:
        if buf and len(buf) + len(p) + 1 > CHUNK_SIZE:
            chunks.append(buf)
            buf = buf[-OVERLAP:] + "\n" + p   # 重叠=上一块尾部，保边界句
        else:
            buf = f"{buf}\n{p}" if buf else p
    if buf:
        chunks.append(buf)
    # 标题前缀：让块单独被检索到时仍知道出自哪篇（重排与引用展示都靠它）
    return [f"{title}\n{c}" if title else c for c in chunks]