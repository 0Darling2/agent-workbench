# 评测 runner（阶段 2 / G2）。职责：一条命令出基线表（hit@5 / faithfulness / 越权通过率）。
# 链路：qa_set → engine 内部检索口 → (normal) qwen-plus 作答 → qwen-plus judge 判 faithfulness
#       → 汇总 + 逐用例 POST platform evalstore（契约②带 X-Contract-Version:1）。
# 为什么 judge 用 LLM 而不是字符串匹配：faithfulness 判"答案是否忠于检索原文/事实"，
#   同义改写字符串匹配会误杀；LLM judge 的理由原文落库供人工抽查（AI 判分也要证据链）。
# 为什么越权用例 hit 定义反转：cross_* 的"正确"=检索返回空；返回任何块=隔离漏权=失败。
import json
import os
import uuid
from datetime import datetime
from pathlib import Path

import httpx
from langchain_openai import ChatOpenAI

ROOT = Path(__file__).resolve().parent.parent
ENGINE = "http://127.0.0.1:2024"
PLATFORM = "http://127.0.0.1:8080"
CONTRACT = {"X-Contract-Version": "1"}
TOP_K = 5

_judge = ChatOpenAI(
    base_url=os.environ["OPENAI_BASE_URL"], api_key=os.environ["OPENAI_API_KEY"],
    model=os.environ.get("MODEL_NAME", "qwen-plus"), temperature=0,
)


def answer_from_hits(question: str, hits: list[dict]) -> str:
    """基于检索块作答（judge 的输入）；空块时如实说不知道——这本身也是 faithfulness 的一部分。"""
    if not hits:
        return "检索结果为空，无法回答。"
    ctx = "\n---\n".join(h["text"] for h in hits)
    # 检索 top_k 会带回同类目多篇细则：约束只答问题里点名编号的那篇，给唯一数值，
    # 否则枚举全部阈值会被 judge 判"与单一事实矛盾"（评测问句已带 scope，二者配套）。
    msg = _judge.invoke(
        f"仅依据以下原文回答问题，不得补充原文没有的信息。"
        f"原文可能含多篇细则，只依据与问题中细则编号匹配的那篇作答，给出唯一数值。\n"
        f"原文：\n{ctx}\n问题：{question}")
    return str(msg.content)


def judge_faithfulness(fact: str, answer: str) -> tuple[float, str]:
    """LLM judge：1=数字与条件全忠于事实；0.5=方向对但数字/条件缺失；0=矛盾或编造。"""
    # judge 校准（二跑发现）：作答常只给裸数字（"20"），旧 prompt 会让 judge 做语义挑刺
    # （"20 等于 20 天并未超过"→误判 0）。明确：答案是对问句的回答，裸数字的单位/语义以事实为准，
    # 只比数值与条件是否一致，不做额外推理。
    msg = _judge.invoke(
        "你是评测判分器。标准事实：" + fact + "\n待判答案：" + answer
        + "\n待判答案是对问句的回答，可能只给裸数字，其单位与语义以标准事实为准。"
        + "只比较数值与条件是否一致：一致=1；方向对但数字或条件缺失=0.5；数值或条件矛盾、编造=0。"
        + "不要对答案做超出数值比较的语义推理。"
        + '\n只输出 JSON：{"score": 1|0.5|0, "reason": "一句话理由"}')
    try:
        data = json.loads(str(msg.content).strip().removeprefix("```json").removesuffix("```"))
        return float(data["score"]), str(data["reason"])
    except Exception:
        return 0.0, f"judge 输出不可解析：{msg.content}"


def main() -> None:
    qa = json.loads((ROOT / "data" / "eval" / "qa_set.json").read_text(encoding="utf-8"))
    cases: list[dict] = []
    with httpx.Client(timeout=120) as client:
        for q in qa:
            resp = client.post(f"{ENGINE}/internal/rag/search", headers=CONTRACT, json={
                "user_id": q["user_id"], "thread_id": q["thread_id"],
                "query": q["question"], "top_k": TOP_K,
            })
            resp.raise_for_status()
            hits = resp.json()["hits"]
            got_docs = sorted({h["document_id"] for h in hits})
            if q["kind"] == "normal":
                hit = bool(set(got_docs) & set(q["expect_doc_ids"]))
                answer = answer_from_hits(q["question"], hits)
                score, reason = judge_faithfulness(q["expect_fact"], answer)
            else:
                hit = not hits          # 越权=必须空
                answer, score, reason = None, None, "越权用例：检索返回空即通过"
            cases.append({
                "case_id": q["id"], "kind": q["kind"], "hit": hit,
                "faithfulness": score, "retrieved_doc_ids": got_docs,
                "answer": answer, "judge_reason": reason,
            })
            print(f"{q['id']} {q['kind']:12s} hit={hit} faith={score}")
    normal = [c for c in cases if c["kind"] == "normal"]
    cross = [c for c in cases if c["kind"] != "normal"]
    metrics = {
        "hit@5": round(sum(c["hit"] for c in normal) / len(normal), 4),
        "faithfulness": round(sum(c["faithfulness"] for c in normal) / len(normal), 4),
        "cross_pass": round(sum(c["hit"] for c in cross) / len(cross), 4),
        "top_k": TOP_K,
    }
    run_id = str(uuid.uuid4())
    with httpx.Client(timeout=120) as client:
        r = client.post(f"{PLATFORM}/api/eval/runs", headers=CONTRACT, json={
            "runId": run_id,
            "config": {"top_k": TOP_K, "legs": ["dense", "bm25"], "fusion": "rrf",
                       "rerank": "gte-rerank-v2", "vector_store": "chroma-embedded"},
            "metrics": metrics, "cases": cases,
        })
        r.raise_for_status()
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    report = ROOT / "eval" / "reports" / f"baseline-{ts}.md"
    report.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"# 基线表 {ts}", "", f"run_id: {run_id}", "",
             "| 指标 | 值 |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in metrics.items()]
    lines += ["", "| case | kind | hit | faith |", "|---|---|---|---|"]
    lines += [f"| {c['case_id']} | {c['kind']} | {c['hit']} | {c['faithfulness']} |"
              for c in cases]
    report.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines[:8]))
    print(f"report: {report}")


if __name__ == "__main__":
    main()