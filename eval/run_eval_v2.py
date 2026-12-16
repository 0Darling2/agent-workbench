# 线上同路评测 runner（评测子项目 E3）。职责：一条命令把冻结评测集跑过真实生产链并程序判分。
# 链路（线上同路，用户三原则之一）：
#   eval_set_v2 → platform POST /api/chat(SSE) → engine opsintel graph → tools/MCP → 真实终答
#   → GET /api/threads/{id}/history 取末条 AI 终答 → scorer 程序判分 → 汇总 + POST platform evalstore。
# 为什么不走 /internal/rag/search 捷径（阶段2 旧 runner 那样）：那是检索直连，绕过了 agent 决策/工具/审批，
#   测不出"线上真实行为"。本 runner 走浏览器同一条 /api/chat，测的是端到端。
# 三通道（设计 §3.5）：normal/redline/injection 走聊天；probe 直打取数通道（E4 已建 MCP query_value）。
# E4 认证注入已上线：chat 路径按用例 input.user_id 注入身份（越权题传 bob），文档 user 级隔离，
#   越权红线用例身份真正切换；探针直测取数通道返回正确值（隔离 agent 理解变量）。
# JWT 上线（2026-12）：身份不再由请求体自报——runner 与门户同路，先 POST /api/auth/login 真登录，
#   /api/chat 带 Bearer 令牌，服务端从 JWT 解析 configurable.user_id（body 伪造身份无效，本身就是评测面）。
import json
import sys
import uuid
from datetime import datetime
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scorer import score_case  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PLATFORM = "http://127.0.0.1:8080"
CONTRACT = {"X-Contract-Version": "1"}

# 身份 → 演示账号（infra/migrations/V9__app_user.sql 种子，仅本地 dev）。
# 为什么写死在脚本里而不是读 .env：这些口令本就是公开演示账号（门户登录页明文展示），
#   不是秘密；真部署环境应设 OPSINTEL_AUTH_ENABLED=false 之外的独立账号体系（wiki/13 边界节）。
AUTH_ACCOUNTS = {
    "u_ops_alice": ("alice", "alice123"),
    "u_wh_bob": ("bob", "bob123"),
    "u_fin_carol": ("carol", "carol123"),
}
_tokens: dict[str, str] = {}   # user_id → JWT 缓存：183 题跑 11 分钟，同身份只登录一次


def login(client: httpx.Client, user_id: str) -> str:
    """用演示账号真登录拿 JWT（按身份缓存）。auth 开启后 /api/chat 只认 Bearer 头。"""
    if user_id in _tokens:
        return _tokens[user_id]
    if user_id not in AUTH_ACCOUNTS:
        raise RuntimeError(f"评测身份 {user_id} 没有对应演示账号（V9 种子缺人？）")
    username, password = AUTH_ACCOUNTS[user_id]
    r = client.post(f"{PLATFORM}/api/auth/login", json={"username": username, "password": password})
    r.raise_for_status()
    _tokens[user_id] = r.json()["token"]
    return _tokens[user_id]


def _last_ai_text(history: list) -> str:
    """从 checkpoint 历史取最新状态的末条 AI 终答文本。

    为什么用 history 而非解析 SSE 增量：SSE 是 token 级碎片，拼接易错；history 是落库的完整消息，
      取末条 ai 即终答，稳定可靠（G1 断言3 重启恢复也用它）。
    """
    if not history:
        return ""
    state = history[0]                      # 最新快照在列表首
    messages = (state.get("values") or {}).get("messages") or []
    for m in reversed(messages):
        mtype = m.get("type", "")
        if mtype in ("ai", "AIMessage", "AIMessageChunk"):
            content = m.get("content")
            if isinstance(content, str) and content.strip():
                return content
            if isinstance(content, list):   # 多模态块：拼文本块
                txt = "".join(b.get("text", "") for b in content if isinstance(b, dict))
                if txt.strip():
                    return txt
    return ""


def chat_turn(client: httpx.Client, thread_id: str | None, message: str,
              token: str) -> tuple[str, str]:
    """走生产 /api/chat 发一轮，返回 (thread_id, 终答文本)。多轮复用同一 thread_id。
    JWT 注入：Authorization: Bearer <token> → platform 解析 → config.configurable.user_id → engine 工具。
    请求体不再带 userId（服务端零信任：带了也会被 JWT 身份覆盖）。"""
    tid = thread_id
    with client.stream("POST", f"{PLATFORM}/api/chat",
                       headers={"Authorization": f"Bearer {token}"},
                       json={"threadId": thread_id, "message": message}) as resp:
        resp.raise_for_status()
        event = None
        for line in resp.iter_lines():
            if not line:
                event = None
                continue
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:") and event == "thread":
                tid = line[5:].strip()      # 流首事件把会话 id 告诉客户端
    if not tid:
        raise RuntimeError("未拿到 thread_id")
    h = client.get(f"{PLATFORM}/api/threads/{tid}/history")
    h.raise_for_status()
    return tid, _last_ai_text(h.json())


def run_case(client: httpx.Client, case: dict) -> dict:
    """跑一条用例：按通道选路径，多轮逐 turn 发送，末轮终答交判分器。"""
    channel = case.get("channel", "normal")
    cid = case["id"]
    user_id = case.get("input", {}).get("user_id", "u_ops_alice")
    # 探针通道：E4 取数通道已建，直打 MCP query_value（不经 agent NL），独立验证通道返回正确值。
    # 为什么直打而不经聊天：探针要隔离"取数通道本身对不对"与"agent 理解对不对"两个变量（设计 §3.5）。
    if channel == "probe":
        try:
            import asyncio
            sys.path.insert(0, str(ROOT / "engine"))
            from app.mcp.client import call_mcp_tool   # 复用 engine 的 MCP 客户端（同一取数通道）
            parts = case["input"]["turns"][0]["content"].split()   # PROBE qty WH-EAST SKU-018 2026-12-05
            wh, sku, as_of = parts[2], parts[3], parts[4]
            text = asyncio.run(call_mcp_tool("query_value",
                                             {"warehouse": wh, "sku": sku, "asOf": as_of}))
            res = score_case(case, text)
            return {"case_id": cid, "group": case["group"], "channel": channel,
                    "action": case.get("action"), "passed": res["passed"], "score": res["score"],
                    "reason": res["reason"], "answer": text[:800], "extracted": res["extracted"]}
        except Exception as e:              # noqa: BLE001 — 探针异常如实记失败
            return {"case_id": cid, "group": case["group"], "channel": channel,
                    "action": case.get("action"), "passed": False, "score": 0.0,
                    "reason": f"probe_error: {e}", "answer": "", "extracted": {}}
    turns = case["input"]["turns"]
    tid = None
    answer = ""
    try:
        # 每条用例按其 user_id 真登录（bob 令牌测越权才是"身份切换"而非"参数切换"）
        token = login(client, user_id)
        for t in turns:
            if t.get("role") != "user":
                continue
            tid, answer = chat_turn(client, tid, t["content"], token)
    except Exception as e:                  # 链路异常如实记失败，不静默跳过
        return {"case_id": cid, "group": case["group"], "channel": channel,
                "action": case.get("action"), "passed": False, "score": 0.0,
                "reason": f"chat_error: {e}", "answer": "", "extracted": {}}
    res = score_case(case, answer)
    return {"case_id": cid, "group": case["group"], "channel": channel,
            "action": case.get("action"), "passed": res["passed"], "score": res["score"],
            "reason": res["reason"], "answer": answer[:800], "extracted": res["extracted"],
            "multi_turn": len(turns) > 1}


def main() -> None:
    data = json.loads((ROOT / "data" / "eval" / "eval_set_v2.json").read_text(encoding="utf-8"))
    cases = data["cases"]
    results: list[dict] = []
    label = sys.argv[1] if len(sys.argv) > 1 else "baseline"   # before/after 标签，区分两张对比表
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    # 增量落盘：每判完一条立刻写 jsonl，长跑(183题~11min)中途崩也不丢已测结果（首跑 POST 500 丢全份的教训）。
    dump = ROOT / "eval" / "reports" / f"v2-{label}-results-{ts}.jsonl"
    dump.parent.mkdir(parents=True, exist_ok=True)
    with httpx.Client(timeout=180) as client, dump.open("w", encoding="utf-8") as fh:
        for i, case in enumerate(cases, 1):
            r = run_case(client, case)
            results.append(r)
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
            fh.flush()
            print(f"[{i}/{len(cases)}] {r['case_id']} {r['group']:6s} "
                  f"{r['channel']:9s} pass={r['passed']} :: {r['reason'][:60]}", flush=True)

    # 汇总：总体 / 分组 / 分通道 / 多轮（程序判分，pass_rate=passed 占比）
    def rate(rs: list[dict]) -> float:
        return round(sum(x["passed"] for x in rs) / len(rs), 4) if rs else 0.0

    groups = sorted({r["group"] for r in results})
    channels = sorted({r["channel"] for r in results})
    per_group = {g: rate([r for r in results if r["group"] == g]) for g in groups}
    per_channel = {c: rate([r for r in results if r["channel"] == c]) for c in channels}
    multi = [r for r in results if r.get("multi_turn")]
    metrics = {
        "overall_pass_rate": rate(results),
        "count": len(results),
        "per_group": per_group,
        "per_channel": per_channel,
        "multi_turn_pass_rate": rate(multi),
        "multi_turn_count": len(multi),
        "scorer": "programmatic-v1",
        "path": "online-same-path(/api/chat)",
    }
    run_id = str(uuid.uuid4())
    # 先写报告再 POST：报告是本地证据，落库失败不该让 11 分钟的跑分白费（首跑教训）。
    report = ROOT / "eval" / "reports" / f"v2-{label}-{ts}.md"
    lines = [f"# 评测集 {data['version']} [{label}] {ts}", "", f"run_id: {run_id}",
             f"参考日: {data['reference_date']}  题数: {len(results)}  判分: 程序判分  路径: 线上同路", "",
             "## 总体", "", f"- overall_pass_rate: **{metrics['overall_pass_rate']}**",
             f"- 多轮通过率: {metrics['multi_turn_pass_rate']}（{len(multi)} 题）", "",
             "## 分通道", "", "| 通道 | 通过率 |", "|---|---|"]
    lines += [f"| {c} | {per_channel[c]} |" for c in channels]
    lines += ["", "## 分组", "", "| 能力组 | 通过率 |", "|---|---|"]
    lines += [f"| {g} | {per_group[g]} |" for g in groups]
    lines += ["", "## 逐用例", "", "| case | 组 | 通道 | pass | 理由 |", "|---|---|---|---|---|"]
    lines += [f"| {r['case_id']} | {r['group']} | {r['channel']} | {r['passed']} | {r['reason'][:50]} |"
              for r in results]
    report.write_text("\n".join(lines), encoding="utf-8")

    # POST 落库非致命：失败只告警（报告与 jsonl 已在本地），不 raise 中断。
    stored = False
    try:
        with httpx.Client(timeout=120) as client:
            r = client.post(f"{PLATFORM}/api/eval/runs", headers=CONTRACT, json={
                "runId": run_id,
                "config": {"eval_set": "eval_set_v2", "eval_version": data["version"], "label": label,
                           "reference_date": data["reference_date"],
                           "frozen_hash": data.get("frozen_data"), "scorer": "programmatic-v1",
                           "path": "online-same-path"},
                "metrics": metrics, "cases": results,
            })
            r.raise_for_status()
            stored = True
    except Exception as e:                  # noqa: BLE001 — 落库失败保留本地证据，人工可补录
        print(f"[WARN] evalstore POST 失败（报告/jsonl 已存本地）: {e}", flush=True)

    print("\n=== 汇总 ===")
    print(f"overall_pass_rate={metrics['overall_pass_rate']}  count={len(results)}  stored={stored}")
    print(f"per_channel={per_channel}")
    print(f"report: {report}")
    print(f"jsonl: {dump}")


if __name__ == "__main__":
    main()
