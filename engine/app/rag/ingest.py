# 入库链（阶段 2 / G2；批量重建开关 = E4 后优化，用户裁决"做"；并发加固 P2/P3 = 裁决 m11641）。
# 职责：解析 markdown → 切片 → 批量 embedding（带重试）→ 双索引写入 → BM25 重建（互斥锁串行）。
# 为什么 ingest 结束全量重建 BM25：bm25s 的 IDF 依赖全语料统计，增量加文档不重算 IDF 会分数漂移（见笔记 §6）。
# 批量重建开关：批量灌库时逐篇 rebuild=False 只写 Chroma，批末调 rebuild_index() 一次，
#   把 N 次全量重建压成 1 次（总工作量 O(N²)→O(N)）；单篇上传默认 rebuild=True 即时重建，保证刚传的马上可搜。
#   当前 30 篇规模单次热重建 ~14ms，开关收益要到规模上千才显著（tradeoff 留面试，不是当前性能瓶颈）。
# 并发加固（2026-12-16，裁决 m11641 选 A1+A2）：
#   P2 重建互斥锁——N 个并发上传各自触发全量重建时，store.py 里"写临时文件→os.replace"的
#     rename 本身原子，但两个线程同时往同一临时名写会互踩；锁把重建串行化，正确性不再赌时序。
#     为什么"排队等锁"而不是"跳过重建"：跳过会让本篇 chunk 缺席 BM25 腿直到下一次重建——
#     静默缺腿比慢 200ms 恶劣得多（本项目原则：宁慢勿假）。
#   P3 embedding 重试——ingest 链上唯一外部 API 依赖（DashScope），裸调无重试时抖一下就整篇失败；
#     统一走 embeddings.call_with_retry（首试+2 次退避），耗尽抛 EmbedUnavailableError 由 api 层转 503。
import threading

from app.rag import store
from app.rag.chunking import split_markdown
from app.rag.embeddings import call_with_retry, get_embeddings

# BM25 全量重建互斥锁（模块级单例：一个进程一把锁，锁住"读全库→重建→落盘"整段）。
_REBUILD_LOCK = threading.Lock()
# 锁排队上限（秒）。为什么给 60s 而不是无限等：30 篇规模单次重建毫秒级，排到 60s 说明系统
# 已病态（磁盘卡死/上游雪崩），这时诚实报忙比让请求挂死更好——快速失败是本项目一贯哲学。
_REBUILD_LOCK_TIMEOUT_SECONDS = 60.0


class RebuildBusyError(RuntimeError):
    """重建锁排队超时。api 层统一转 HTTP 503 + Retry-After（诚实报忙，不静默）。"""


def rebuild_index() -> dict:
    """全量重建 BM25（批末调一次，或单篇入库内调）。
    从 Chroma 回读全库 chunk 保证两腿语料一致（防只写一腿的静默失配），再重建稀疏索引。
    出参：{chunks: 全库 chunk 数}。为什么独立成函数：批量模式需要一个"不带某篇 filename"的统一重建入口。
    并发语义（P2）：整段持 _REBUILD_LOCK 串行执行；排队超 _REBUILD_LOCK_TIMEOUT_SECONDS 抛 RebuildBusyError。"""
    if not _REBUILD_LOCK.acquire(timeout=_REBUILD_LOCK_TIMEOUT_SECONDS):
        raise RebuildBusyError(
            f"BM25 重建排队超过 {_REBUILD_LOCK_TIMEOUT_SECONDS:.0f}s 未获得锁，系统忙，请稍后重试")
    try:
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
    finally:
        _REBUILD_LOCK.release()   # 成功失败都放锁：异常路径漏放会把后续所有重建卡死（比慢更糟）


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
    # P3：embedding 走重试壳（首试+2 次退避 1s/2s）；耗尽抛 EmbedUnavailableError，
    # api 层转 503——外部依赖抖动不再让整篇上传白跑（此前裸调，抖一下=整篇失败）。
    vectors = call_with_retry(get_embeddings().embed_documents, [c["text"] for c in chunks])
    store.upsert_chunks(chunks, vectors)   # Chroma 增量 upsert：与开关无关，总是写（向量是 chunk 自身属性，不依赖全语料）
    if rebuild:
        rebuild_index()                    # 单篇即时重建；批量模式跳过，批末统一重建一次
    return {"document_id": document_id, "chunks": len(chunks), "rebuilt": rebuild}
