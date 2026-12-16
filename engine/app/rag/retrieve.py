# 检索融合与重排（阶段 2 / G2）。职责：Dense+BM25 两腿 → RRF 融合 → cross-encoder 重排 → top_k。
#教材仓库参照：Dense+BM25+RRF+重排 同链路；RRF 公式 score=Σ 1/(k+rank)，k=60 为原论文默认。
# 为什么 RRF 而不是加权分数融合：两腿分数量纲不同（余弦 0~1 vs BM25 无上界），加权需调参且跨语料不稳；
# RRF 只用排名，免调参、对单腿异常鲁棒（面试 tradeoff 点）。
# 为什么重排可降级：gte-rerank 走 DashScope 原生 API，故障时退回 RRF 序——检索可用性优先于精度，
# 与阶段 4 模型 fallback 同哲学（降级要留痕：返回里带 reranked 标志）。
import os

import httpx

from app.rag import store
from app.rag.embeddings import call_with_retry, get_embeddings

RRF_K = 60          # RRF 常数：越大越平滑两腿差异，60=原论文与教材仓库默认
LEG_TOP = 20        # 每腿召回数：重排候选池，太小漏召回太大浪费重排配额
RERANK_URL = "https://dashscope.aliyuncs.com/api/v1/services/rerank/text-rerank/text-rerank"


def _rrf(dense_ids: list[str], sparse_ids: list[str]) -> list[str]:
    """入参：两腿按各自分数降序的 chunk_id 列表；出参：RRF 融合降序 id 列表。"""
    scores: dict[str, float] = {}
    for ids in (dense_ids, sparse_ids):
        for rank, cid in enumerate(ids):
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (RRF_K + rank + 1)  # rank 从 1 起
    return sorted(scores, key=lambda c: scores[c], reverse=True)


def _rerank(query: str, docs: list[dict], top_k: int) -> tuple[list[dict], bool]:
    """cross-encoder 重排；失败返回 (原序, False) 降级留痕。入参 docs 需含 text 键。"""
    try:
        resp = httpx.post(
            RERANK_URL,
            headers={"Authorization": f"Bearer {os.getenv('OPENAI_API_KEY')}"},
            json={
                "model": os.getenv("RERANK_MODEL", "gte-rerank-v2"),
                "input": {"query": query, "documents": [d["text"] for d in docs]},
                "parameters": {"top_n": top_k, "return_documents": False},
            },
            timeout=30,
        )
        resp.raise_for_status()
        results = resp.json()["output"]["results"]
        return [docs[r["index"]] for r in results], True
    except Exception:   # 降级不抛：检索链可用性优先，reranked=False 供评测与面试解释
        return docs[:top_k], False


def search(user_id: str, query: str, top_k: int = 5,
           document_ids: list[str] | None = None) -> dict:
    """隔离检索主入口（E4 修订：user + document 两元，去 thread 腿，用户裁决 m02936）。
    出参：{hits:[{chunk_id,document_id,text,score}], reranked:bool}。
    越权（user 不对）时 allowed 为空 → 两腿都空 → hits=[]（越权红线断言靠它，user 腿独立承担）。"""
    allowed = store.allowed_chunk_ids(user_id, document_ids)
    if not allowed:
        return {"hits": [], "reranked": False}
    # Dense 腿：Chroma where 已带隔离（仅 user 腿），n_results 取候选池
    # P3（裁决 m11641）：查询向量化同样走重试壳——检索腿对 DashScope 的依赖与入库腿同款，
    # 耗尽抛 EmbedUnavailableError（工具层如实报"检索暂不可用"，模型可转述，不静默给空结果）。
    dense = store.get_collection().query(
        query_embeddings=[call_with_retry(get_embeddings().embed_query, query)],
        n_results=min(LEG_TOP, len(allowed)),
        where={"user_id": user_id},
    )
    dense_ids = [i for i in dense["ids"][0] if i in allowed]
    # BM25 腿：全量打分后只保留授权集合（store 注释里的 tradeoff）
    index, chunks = store.load_bm25()
    q_tokens = __import__("jieba").lcut(query)
    # bm25s 约定（读源码 __init__.py:622-635 确认）：get_scores 只收扁平 token 列表，
    # 返回一维向量（每个 chunk 一个分）；首跑 500 根因就是多写了 [0] 取成标量。
    scores = index.get_scores(q_tokens)
    order = sorted(range(len(chunks)), key=lambda i: scores[i], reverse=True)
    sparse_ids = [chunks[i]["chunk_id"] for i in order
                  if chunks[i]["chunk_id"] in allowed][:LEG_TOP]
    fused = _rrf(dense_ids, sparse_ids)[:LEG_TOP]
    by_id = {c["chunk_id"]: c for c in chunks}
    docs = [by_id[c] for c in fused if c in by_id]
    reranked_docs, ok = _rerank(query, docs, top_k)
    return {
        "hits": [{"chunk_id": d["chunk_id"], "document_id": d["document_id"],
                  "text": d["text"], "score": i} for i, d in enumerate(reranked_docs)],
        "reranked": ok,
    }