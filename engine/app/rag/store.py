# 双索引存储（阶段 2 / G2）。职责：Dense 腿=Chroma 嵌入式；BM25 腿=bm25s+jieba；隔离=元数据过滤。
#教材仓库参照：Milvus user_id 分区 + BM25 稀疏腿；本项目 dev 形态用 Chroma where 过滤等价实现
# 隔离三元组 user+thread+document_id（用户裁决 m00993：dev 嵌入式 / 部署 Milvus）。
# 为什么 BM25 索引全局建、检索后过滤：bm25s 无元数据概念；30 文档规模全量打分毫秒级，
# 过滤放在打分后不影响正确性（只影响性能，规模上来再换分区索引——面试可讲的 tradeoff）。
import json
from pathlib import Path

import bm25s
import chromadb
import jieba

ENGINE_DIR = Path(__file__).resolve().parent.parent.parent   # engine/
CHROMA_DIR = ENGINE_DIR / ".chroma"                          # 本地持久化目录（gitignore）
BM25_DIR = ENGINE_DIR / ".bm25"                              # 稀疏索引+chunk 登记表（gitignore）
COLLECTION = "opsintel_docs"


def _client() -> chromadb.ClientAPI:
    """Chroma 持久化客户端：进程内嵌、落盘本地目录，重启不丢（与 dev checkpoint 同形态哲学）。"""
    return chromadb.PersistentClient(path=str(CHROMA_DIR))


def get_collection() -> chromadb.Collection:
    """余弦空间：embedding 已归一化时余弦=内积，阈值语义直观（1=同向）。"""
    return _client().get_or_create_collection(
        COLLECTION, metadata={"hnsw:space": "cosine"})


def upsert_chunks(chunks: list[dict], vectors: list[list[float]]) -> None:
    """入参：chunks=[{chunk_id,user_id,thread_id,document_id,text}]，vectors 同序；幂等 upsert。"""
    get_collection().upsert(
        ids=[c["chunk_id"] for c in chunks],
        embeddings=vectors,
        documents=[c["text"] for c in chunks],
        metadatas=[{k: c[k] for k in ("user_id", "thread_id", "document_id")} for c in chunks],
    )


def rebuild_bm25(all_chunks: list[dict]) -> None:
    """全量重建稀疏索引：ingest 后调用；chunk 登记表落盘供检索后过滤与回查文本。"""
    BM25_DIR.mkdir(parents=True, exist_ok=True)
    corpus_tokens = [jieba.lcut(c["text"]) for c in all_chunks]   # jieba 中文分词=教材同款
    index = bm25s.BM25()
    index.index(corpus_tokens)
    index.save(str(BM25_DIR))
    (BM25_DIR / "chunks.json").write_text(
        json.dumps(all_chunks, ensure_ascii=False), encoding="utf-8")


def load_bm25() -> tuple[bm25s.BM25, list[dict]]:
    """出参：(稀疏索引, chunk 登记表)；未 ingest 过时返回空索引语义由调用方判空。"""
    index = bm25s.BM25.load(str(BM25_DIR))
    chunks = json.loads((BM25_DIR / "chunks.json").read_text(encoding="utf-8"))
    return index, chunks


def allowed_chunk_ids(user_id: str, thread_id: str,
                      document_ids: list[str] | None = None) -> set[str]:
    """隔离三元组强制过滤：先问 Chroma 拿授权 chunk 集合，BM25 腿只许在这个集合里排名。
    为什么 dense 腿也再过滤一次：query 的 where 已过滤，但双保险防 where 拼错静默漏权。"""
    where: dict = {"$and": [{"user_id": user_id}, {"thread_id": thread_id}]}
    if document_ids:
        where = {"$and": [{"user_id": user_id}, {"thread_id": thread_id},
                          {"document_id": {"$in": document_ids}}]}
    got = get_collection().get(where=where, include=[])
    return set(got["ids"])