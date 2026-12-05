# 入库链（阶段 2 / G2；批量重建开关 = E4 后优化，用户裁决"做"）。
# 职责：解析 markdown → 切片 → 批量 embedding → 双索引写入。
# 为什么 ingest 结束全量重建 BM25：bm25s 的 IDF 依赖全语料统计，增量加文档不重算 IDF 会分数漂移（见笔记 §6）。
# 批量重建开关：批量灌库时逐篇 rebuild=False 只写 Chroma，批末调 rebuild_index() 一次，
#   把 N 次全量重建压成 1 次（总工作量 O(N²)→O(N)）；单篇上传默认 rebuild=True 即时重建，保证刚传的马上可搜。
#   当前 30 篇规模单次热重建 ~14ms，开关收益要到规模上千才显著（tradeoff 留面试，不是当前性能瓶颈）。
from app.rag import store
from app.rag.chunking import split_markdown
from app.rag.embeddings import get_embeddings


def rebuild_index() -> dict:
    """全量重建 BM25（批末调一次，或单篇入库内调）。
    从 Chroma 回读全库 chunk 保证两腿语料一致（防只写一腿的静默失配），再重建稀疏索引。
    出参：{chunks: 全库 chunk 数}。为什么独立成函数：批量模式需要一个"不带某篇 filename"的统一重建入口。"""
    got = store.get_collection().get(include=["documents", "metadatas"])
    all_chunks = [{
        "chunk_id": cid, "text": txt,
        "user_id": md["user_id"], "thread_id": md["thread_id"],
        "document_id": md["document_id"],
        # source 用 document_id：filename 未持久化进 Chroma 元数据，引用溯源靠 document_id（[DOC-xxx]）
        "source": md["document_id"],
    } for cid, txt, md in zip(got["ids"], got["documents"], got["metadatas"])]
    store.rebuild_bm25(all_chunks)
    return {"chunks": len(all_chunks)}


def ingest_document(user_id: str, thread_id: str, document_id: str,
                    filename: str, content: str, rebuild: bool = True) -> dict:
    """入参：隔离三元组 + 文件名 + 正文 + rebuild 开关；出参：{document_id, chunks, rebuilt}。同 id 重传=幂等覆盖。
    rebuild=True（默认/单篇）：upsert Chroma 后立即全量重建 BM25，刚传的马上可搜。
    rebuild=False（批量）：只 upsert Chroma、跳过重建；调用方须在批末调 rebuild_index() 一次，否则 BM25 腿滞后。"""
    texts = split_markdown(content)
    chunks = [{
        "chunk_id": f"{document_id}#{i}",
        "user_id": user_id, "thread_id": thread_id, "document_id": document_id,
        "text": t, "source": filename,
    } for i, t in enumerate(texts)]
    vectors = get_embeddings().embed_documents([c["text"] for c in chunks])
    store.upsert_chunks(chunks, vectors)   # Chroma 增量 upsert：与开关无关，总是写（向量是 chunk 自身属性，不依赖全语料）
    if rebuild:
        rebuild_index()                    # 单篇即时重建；批量模式跳过，批末统一重建一次
    return {"document_id": document_id, "chunks": len(chunks), "rebuilt": rebuild}
