# 入库链（阶段 2 / G2）。职责：解析 markdown → 切片 → 批量 embedding → 双索引写入。
# 为什么 ingest 结束全量重建 BM25：bm25s 的 IDF 依赖全语料统计，增量加文档不重算 IDF 会分数漂移；
# 30 文档规模重建毫秒级，规模上来再换增量方案（tradeoff 留面试）。
from app.rag import store
from app.rag.chunking import split_markdown
from app.rag.embeddings import get_embeddings


def ingest_document(user_id: str, thread_id: str, document_id: str,
                    filename: str, content: str) -> dict:
    """入参：隔离三元组+文件名+正文；出参：{document_id, chunks}。同 id 重传=幂等覆盖。"""
    texts = split_markdown(content)
    chunks = [{
        "chunk_id": f"{document_id}#{i}",
        "user_id": user_id, "thread_id": thread_id, "document_id": document_id,
        "text": t, "source": filename,
    } for i, t in enumerate(texts)]
    vectors = get_embeddings().embed_documents([c["text"] for c in chunks])
    store.upsert_chunks(chunks, vectors)
    # BM25 登记表=全量 chunk：从 Chroma 回读保证两腿语料一致（防只写一腿的静默失配）
    got = store.get_collection().get(include=["documents", "metadatas"])
    all_chunks = [{
        "chunk_id": cid, "text": txt,
        "user_id": md["user_id"], "thread_id": md["thread_id"],
        "document_id": md["document_id"], "source": filename,
    } for cid, txt, md in zip(got["ids"], got["documents"], got["metadatas"])]
    store.rebuild_bm25(all_chunks)
    return {"document_id": document_id, "chunks": len(chunks)}