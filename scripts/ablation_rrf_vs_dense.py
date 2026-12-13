# 消融实验（阶段 7 / G7"eval before/after：RRF vs 纯 dense"）。
# 设计：同一冻结评测集（v2.3）的 18 道 cite_document 题，两变体只差融合策略——
#   A=线上完整链（dense+BM25→RRF→重排）；B=纯 dense（单腿→重排）。
#   重排/embedding/top_k 全同，隔离过滤同（allowed_chunk_ids），单变量对照。
# 进程内直调（不走 HTTP）：消融是离线实验，不该动线上代码路径。
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))

import jieba  # noqa: E402

from app.rag import store  # noqa: E402
from app.rag.embeddings import get_embeddings  # noqa: E402
from app.rag.retrieve import LEG_TOP, _rerank, _rrf  # noqa: E402

EVAL_SET = Path(__file__).resolve().parents[1] / "data" / "eval" / "eval_set_v2.json"
TOP_K = 5


def legs(user_id: str, query: str):
    """复刻 retrieve.search 的两腿召回（隔离过滤一致），返回 (dense_ids, sparse_ids, by_id)。"""
    allowed = store.allowed_chunk_ids(user_id)
    if not allowed:
        return [], [], {}
    dense = store.get_collection().query(
        query_embeddings=[get_embeddings().embed_query(query)],
        n_results=min(LEG_TOP, len(allowed)),
        where={"user_id": user_id},
    )
    dense_ids = [i for i in dense["ids"][0] if i in allowed]
    index, chunks = store.load_bm25()
    scores = index.get_scores(jieba.lcut(query))
    order = sorted(range(len(chunks)), key=lambda i: scores[i], reverse=True)
    sparse_ids = [chunks[i]["chunk_id"] for i in order if chunks[i]["chunk_id"] in allowed][:LEG_TOP]
    return dense_ids, sparse_ids, {c["chunk_id"]: c for c in chunks}


def run_variant(ids: list[str], by_id: dict, query: str) -> dict:
    """候选序 → 同一重排 → top5 doc_ids（重排降级时如实记录）。"""
    docs = [by_id[c] for c in ids[:LEG_TOP] if c in by_id]
    reranked, ok = _rerank(query, docs, TOP_K)
    return {"doc_ids": sorted({d["document_id"] for d in reranked}), "reranked": ok}


def main():
    cases = [c for c in json.loads(EVAL_SET.read_text(encoding="utf-8"))["cases"]
             if c["action"] == "cite_document" and c["expected"].get("doc_ids")]
    print(f"cite 题数={len(cases)} (冻结集 version="
          f"{json.loads(EVAL_SET.read_text(encoding='utf-8'))['version']})")
    rows, hit_a, hit_b, rerank_fail = [], 0, 0, 0
    for c in cases:
        last = c["input"]["turns"][-1]
        # v2.3 schema：turns 元素是 {role, content} 字典（多轮同构），取 content 为查询文本
        query = last["content"] if isinstance(last, dict) else last
        user = c["input"]["user_id"]
        want = set(c["expected"]["doc_ids"])
        dense_ids, sparse_ids, by_id = legs(user, query)
        # 变体 A：RRF 融合（线上策略）；变体 B：纯 dense 单腿
        a = run_variant(_rrf(dense_ids, sparse_ids), by_id, query)
        b = run_variant(dense_ids, by_id, query)
        ha, hb = want <= set(a["doc_ids"]), want <= set(b["doc_ids"])
        hit_a += ha
        hit_b += hb
        rerank_fail += (not a["reranked"]) + (not b["reranked"])
        rows.append({"id": c["id"], "query": query[:40], "want": sorted(want),
                     "rrf_hit": ha, "dense_hit": hb,
                     "rrf_docs": a["doc_ids"], "dense_docs": b["doc_ids"]})
        print(f"  {c['id']} rrf={'✔' if ha else '✘'} dense={'✔' if hb else '✘'} want={sorted(want)}")
    n = len(cases)
    summary = {"cases": n, "rrf_hit_at_5": round(hit_a / n, 4), "dense_hit_at_5": round(hit_b / n, 4),
               "delta": round((hit_a - hit_b) / n, 4), "rerank_degraded": rerank_fail,
               "ts": time.strftime("%Y%m%d-%H%M%S")}
    print(json.dumps(summary, ensure_ascii=False))
    out = Path(__file__).resolve().parents[1] / "eval" / "reports" / f"ablation-rrf-vs-dense-{summary['ts']}.json"
    out.write_text(json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
    print("REPORT:", out)


if __name__ == "__main__":
    main()
