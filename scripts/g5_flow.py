"""G5 验收流（阶段5）：四断言，全部走**线上同路**（platform /api/chat → engine 真实 agent）。

断言（docs/design/阶段5设计.md §4）：
  1 异步不卡前台：start_async_research 拿到 task_id 后立刻问数值题仍成功；后台 run running→success；check 取回报告。
  2 跨会话记忆：thread A save_rule → thread B（同 user 同 preset）list_rules 能读到；重启后仍在（run-g5-memory.ps1）。
  3 preset 切换 + 记忆不串：audit 工具面无写/无异步；audit 读不到 opsintel 的规则；模型档位按 preset 生效 + 会话级 override。
  4 摘要/offload 可解释：大结果转存 state.large_tool_results（SDK 直查证据）+ read_large_result 分段取回；长对话触发摘要。

为什么用 SDK 直查 thread state：offload/摘要的证据在 state 里（不在对话文本里），
  直接读 values 才是"可解释"的硬证据，而不是靠模型自述。
为什么全异步：httpx.AsyncClient.stream 是异步上下文管理器（首跑用同步 with 炸
  TypeError: '_AsyncGeneratorContextManager' object does not support the context manager protocol）。
  5 replan 的 L2 审批链端到端（m07906 批办补）：首报待审批入台账 → 人工批准 → 带单号重试核销通行证；
    外加 gate 接口非对象 args 返结构化 DENIED（类型校验同批补）。
用法：uv run --project engine python scripts/g5_flow.py [all|memory|replan]
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time

import httpx

PLATFORM = os.environ.get("PLATFORM_BASE_URL", "http://127.0.0.1:8080")
ENGINE = os.environ.get("ENGINE_SELF_URL", "http://127.0.0.1:2024")
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
RESULTS: list[dict] = []

# JWT 上线（2026-12）：/api/chat 在认证拦截名单——harness 先真登录带 Bearer 头（与门户同路）。
# 演示账号=infra/migrations/V9__app_user.sql 种子（仅本地 dev）；body 的 userId 仅作
# auth.enabled=false 时的回退（服务端 attribute 优先，JWT 身份覆盖自报值）。
AUTH_ACCOUNTS = {
    "u_ops_alice": ("alice", "alice123"),
    "u_wh_bob": ("bob", "bob123"),
    "u_fin_carol": ("carol", "carol123"),
    # 全量上锁（2026-12-17，wiki/13 §11）：审批/台账是"人门"，需 admin 令牌；gate 是"机器门"，需契约头
    "u_admin": ("admin", "admin123"),
}
CONTRACT = {"X-Contract-Version": "1"}
_tokens: dict[str, str] = {}


async def login(client: httpx.AsyncClient, user_id: str) -> str:
    """真登录取 JWT（按身份缓存；/api/auth 不在拦截名单，无需令牌）。"""
    if user_id not in _tokens:
        username, password = AUTH_ACCOUNTS[user_id]
        r = await client.post(f"{PLATFORM}/api/auth/login",
                              json={"username": username, "password": password}, timeout=30)
        r.raise_for_status()
        _tokens[user_id] = r.json()["token"]
    return _tokens[user_id]


def record(name: str, passed: bool, detail: str) -> None:
    RESULTS.append({"name": name, "passed": bool(passed), "detail": detail})
    print(f"[{'PASS' if passed else 'FAIL'}] {name} :: {detail}", flush=True)


async def chat(client: httpx.AsyncClient, message: str, preset: str = "opsintel",
               user: str = "u_ops_alice", thread: str | None = None,
               model: str | None = None) -> tuple[str, str, float]:
    """走线上同路发一轮对话：POST /api/chat（SSE）拿 thread_id，再 GET history 取末条 ai 文本。

    为什么取 history 而不是拼 SSE 增量：history 是 checkpoint 里的权威快照（与评测 runner 同一套读法），
    避免流式分片/工具消息混入导致断言不稳。
    """
    body = {"message": message, "userId": user, "preset": preset}
    if thread:
        body["threadId"] = thread
    if model:
        body["model"] = model
    t0 = time.time()
    tid = thread or ""
    token = await login(client, user)   # 每条断言的身份先登录（alice 为主，断言3 涉及多 preset 同 user）
    async with client.stream("POST", f"{PLATFORM}/api/chat",
                             headers={"Authorization": f"Bearer {token}"},
                             json=body, timeout=300) as resp:
        resp.raise_for_status()
        event = ""
        async for line in resp.aiter_lines():
            if not line:
                continue
            if line.startswith("event:"):
                event = line.split(":", 1)[1].strip()
            elif line.startswith("data:") and event == "thread":
                tid = line.split(":", 1)[1].strip()
                event = ""
    latency = time.time() - t0
    hist = (await client.get(f"{PLATFORM}/api/threads/{tid}/history", timeout=60)).json()
    text = ""
    if isinstance(hist, list) and hist:
        msgs = (hist[0].get("values") or {}).get("messages") or []
        for m in reversed(msgs):
            if m.get("type") == "ai" and m.get("content"):
                text = m["content"] if isinstance(m["content"], str) else str(m["content"])
                if text.strip():
                    break
    return tid, text, latency


async def _sdk():
    from langgraph_sdk import get_client
    return get_client(url=ENGINE)


async def assertion1_async(client: httpx.AsyncClient) -> None:
    """断言1：异步深研不卡前台 + 后台跑完 + check 取回报告。"""
    tid, text, _ = await chat(client,
        "请启动一项后台深度研究：对比华东仓与华南仓 SKU-001 在 2026-12-05 的库存件数与近30天周转天数，"
        "结合制度条文判断是否存在滞销风险并产出报告。请用 start_async_research 启动，"
        "启动后把 task_id 告诉我即可，不要等结果。")
    m = UUID_RE.search(text or "")
    if not m:
        record("1a 启动异步拿 task_id", False, f"回答里没有 task_id：{(text or '')[:200]}")
        return
    task_id = m.group(0)
    record("1a 启动异步拿 task_id", True, f"task_id={task_id}")

    # 前台立刻问数值题：后台还在跑，前台必须照常答（这就是"不卡"）
    sdk = await _sdk()
    runs = await sdk.runs.list(task_id, limit=1)
    bg_status = runs[0].get("status") if runs else "none"
    ftid, ftext, flat = await chat(client, "华东仓 SKU-001 现在库存多少件？")
    ok = "331" in (ftext or "") and flat < 30
    record("1b 后台跑着前台不卡", ok,
           f"前台时延={flat:.1f}s 含331={'331' in (ftext or '')} 当时后台状态={bg_status}")

    # 等后台跑完（轮询终态），再 check 取报告
    status = bg_status
    deadline = time.time() + 420
    while time.time() < deadline:
        runs = await sdk.runs.list(task_id, limit=1)
        status = runs[0].get("status") if runs else "none"
        if status in {"success", "error", "timeout", "cancelled", "interrupted"}:
            break
        await asyncio.sleep(10)
    record("1c 后台 run 到达 success", status == "success", f"最终状态={status}")

    _, rtext, _ = await chat(client, f"查一下后台任务 {task_id} 的进度，把报告给我", thread=ftid)
    has_report = len(rtext or "") > 200 and ("SKU-001" in rtext or "结论" in rtext or "报告" in rtext)
    record("1d check 取回报告", has_report, f"报告长度={len(rtext or '')} 摘要={(rtext or '')[:120]}")

    # 1e 报告全文可拿到：报告长度随研究内容浮动——超阈值会被 offload（需分段取回），
    #    未超阈值则内联返回。两种都算"拿到全文"，断言按实际路径判，不假设一定转存。
    fthread = await sdk.threads.get(ftid)
    foff = (fthread.get("values") or {}).get("large_tool_results") or {}
    rep_id = next((k for k, v in foff.items() if v.get("tool") == "check_async_task"), None)
    if rep_id:
        _, full, _ = await chat(client,
            f"请用 read_large_result 读取转存结果 {rep_id} 的第 1 到 50 行原文", thread=ftid)
        ok = len(full or "") > 500 and ("SKU-001" in (full or "") or "周转" in (full or ""))
        record("1e 报告全文可取回（转存路径）", ok,
               f"转存字符={foff[rep_id].get('chars')} 取回长度={len(full or '')}")
    else:
        ok = len(rtext or "") > 200 and ("SKU-001" in (rtext or "") or "周转" in (rtext or ""))
        record("1e 报告全文可取回（内联路径）", ok,
               f"本轮报告未超 offload 阈值，内联长度={len(rtext or '')}")


async def assertion2_memory(client: httpx.AsyncClient, read_only: bool = False) -> None:
    """断言2：跨会话记忆（write 段 + read 段）；read_only=True 只验"重启后仍在"。"""
    if not read_only:
        tid_a, wtext, _ = await chat(client,
            "请记住一条长期规则：周转天数超过 30 天即视为滞销，必须提示风险。请用 save_rule 写进长期记忆。")
        record("2a save_rule 写入", "已记住" in (wtext or "") or "记忆" in (wtext or ""),
               f"threadA={tid_a[:8]} 回答={(wtext or '')[:120]}")
    tid_b, rtext, _ = await chat(client, "请用 list_rules 列出我当前的常驻规则全文")
    # 防假通过：模型可能"举例提到"规则文本却实际记忆为空（实测踩过）。
    # 因此既要命中规则关键词，又要排除空记忆话术，并拿存储层硬证据（SDK Store / engine PG）。
    mentions = "30" in (rtext or "") and "滞销" in (rtext or "")
    empty_talk = any(k in (rtext or "") for k in ("为空", "尚未保存", "没有常驻规则", "未保存"))
    hard = await _memory_evidence()
    ok = mentions and not empty_talk and hard
    record("2b 跨会话读到规则" + ("（重启后）" if read_only else ""), ok,
           f"threadB={tid_b[:8]} 存储层证据={hard} 空记忆话术={empty_talk} 回答={(rtext or '')[:160]}")


async def _memory_evidence() -> bool:
    """存储层硬证据：engine PG 的 agent_rules 有该 (user,preset) 行（裁决 B 的权威存储）。

    也顺带查一次 Store：若将来改回 Store 持久化，这里同样能作证据（不假设唯一底座）。
    """
    try:
        import psycopg
        uri = os.environ.get("RULES_DATABASE_URI", "")
        if uri.startswith("postgres"):
            with psycopg.connect(uri, connect_timeout=3) as conn, conn.cursor() as cur:
                cur.execute("SELECT length(content) FROM agent_rules "
                            "WHERE user_id=%s AND preset=%s", ("u_ops_alice", "opsintel"))
                row = cur.fetchone()
                if row and row[0] > 0:
                    return True
    except Exception:
        pass
    try:
        sdk = await _sdk()
        item = await sdk.store.get_item(("users", "u_ops_alice", "opsintel", "rules"), "Memory.md")
        return bool(item)
    except Exception:
        return False


async def assertion3_preset(client: httpx.AsyncClient) -> None:
    """断言3：preset 工具面差异 + 记忆不串 + 模型档位/override。"""
    data = (await client.get(f"{PLATFORM}/api/presets", timeout=30)).json()
    # 端点返回 {"presets":[...]} 包装（engine /internal/presets 同形）；兼容裸列表
    presets = data.get("presets") if isinstance(data, dict) else data
    by = {p["name"]: p for p in presets}
    audit_tools = set(by.get("audit", {}).get("tools", []))
    research_tools = set(by.get("research", {}).get("tools", []))
    ops_tools = set(by.get("opsintel", {}).get("tools", []))
    ok = ("create_ticket" not in audit_tools and "start_async_research" not in audit_tools
          and "start_async_research" in research_tools and "replan" in research_tools
          and "create_ticket" in ops_tools)
    record("3a 工具面按 preset 差异", ok,
           f"audit={len(audit_tools)} research={len(research_tools)} opsintel={len(ops_tools)}")

    _, atext, _ = await chat(client, "帮我建一张滞销处理工单", preset="audit")
    refused = any(k in (atext or "") for k in ("只读", "无写权限", "抱歉", "无法", "切换"))
    record("3b audit 拒写操作", refused and "CREATED" not in (atext or ""),
           f"回答={(atext or '')[:140]}")

    _, mtext, _ = await chat(client, "请用 list_rules 列出我当前的常驻规则", preset="audit")
    isolated = ("没有常驻规则" in (mtext or "") or "记忆为空" in (mtext or "")) and "滞销" not in (mtext or "")
    record("3c 记忆不串（audit 读不到 opsintel 规则）", isolated, f"回答={(mtext or '')[:140]}")

    await chat(client, "华东仓 SKU-001 现在库存多少件？", preset="audit")
    st = (await client.get(f"{ENGINE}/internal/debug/model-status", timeout=30)).json()
    # 端点用 camelCase（lastModel），内部状态用 snake_case；两种都认，避免键名口径造成假失败
    last = st.get("lastModel") or st.get("last_model")
    record("3d audit 用轻量档", last == "qwen-flash", f"lastModel={last} preset={st.get('lastPreset')}")

    await chat(client, "华东仓 SKU-001 现在库存多少件？", preset="opsintel", model="qwen-max")
    st2 = (await client.get(f"{ENGINE}/internal/debug/model-status", timeout=30)).json()
    last2 = st2.get("lastModel") or st2.get("last_model")
    record("3e 会话级模型 override", last2 == "qwen-max", f"lastModel={last2} preset={st2.get('lastPreset')}")


async def assertion4_context(client: httpx.AsyncClient) -> None:
    """断言4：offload 转存 + 分段取回 + 长对话摘要（证据直查 thread state）。"""
    sdk = await _sdk()
    # 生效阈值从 engine 的 preset 配置读（单一事实来源），不要读 harness 自己的环境变量——
    # 演示档阈值设在 engine 进程里，harness 进程读不到，打印出来会误导。
    pdata = (await client.get(f"{PLATFORM}/api/presets", timeout=30)).json()
    items = pdata.get("presets") if isinstance(pdata, dict) else pdata
    budget = next((p.get("budget") or {} for p in items if p["name"] == "opsintel"), {})
    offload_threshold = budget.get("offload_chars")
    sum_messages = budget.get("sum_messages")
    tid, text, _ = await chat(client, "请用 query_rank 给我滞销排行前 50 名，完整列出所有行")
    thread = await sdk.threads.get(tid)
    values = thread.get("values") or {}
    offloaded = values.get("large_tool_results") or {}
    record("4a 大结果转存 state", bool(offloaded),
           f"转存条目={list(offloaded)[:3]} 生效阈值offload_chars={offload_threshold}")
    if offloaded:
        tcid = next(iter(offloaded))
        entry = offloaded[tcid]
        _, rtext, _ = await chat(client,
            f"请用 read_large_result 读取转存结果 {tcid} 的第 1 到 50 行原文", thread=tid)
        ok = "SKU-" in (rtext or "") and entry.get("chars", 0) > 0
        record("4b read_large_result 分段取回", ok,
               f"全文字符={entry.get('chars')} 取回片段={(rtext or '')[:120]}")
    else:
        record("4b read_large_result 分段取回", False, "没有转存条目可读取")

    # 长对话触发摘要：同一 thread 连续问 8 轮（每轮 human+ai+tool 消息，演示档阈值下必触发）
    stid = tid
    for i in range(8):
        stid, _, _ = await chat(client, f"华东仓 SKU-00{i % 9 + 1} 现在库存多少件？", thread=stid)
    thread2 = await sdk.threads.get(stid)
    msgs = (thread2.get("values") or {}).get("messages") or []
    summary_hit = any(
        isinstance(m.get("content"), str)
        and ("SESSION INTENT" in m["content"] or "summary of the conversation" in m["content"].lower())
        for m in msgs)
    record("4c 长对话触发自动摘要", summary_hit,
           f"消息数={len(msgs)} 摘要标记命中={summary_hit} 生效阈值sum_messages={sum_messages}")


async def assertion5_replan(client: httpx.AsyncClient) -> None:
    """断言5（m07906 批办补）：replan 的 L2 审批链端到端 + gate 接口参数类型校验。

    5a 模型发起 replan → 台账产生 pending 单（此刻不执行任何写）；
    5b 人工批准后带单号重试 → 平台内部取证验签核销 → 台账 used（token 永不进模型上下文）；
    5c gate 接口 args 传非 JSON 对象 → 结构化 DENIED（m07906 补的类型校验，不再 500 抛栈）。
    为什么单号从台账取而不从回答文本取：模型可能转述走样，台账才是权威存储；
    为什么重试时 new_plan 要逐字喂给模型：通行证绑参数摘要，改写即等同篡改（G3 设计的机制），
    所以 harness 从台账 payload 里取出原文喂回去，保证断言测的是审批链而不是模型复述能力。
    """
    tid, text, _ = await chat(client,
        "请启动一项后台深度研究：统计华北仓 2026-12-05 滞销排行前三 SKU 的库存件数。"
        "用 start_async_research 启动，把 task_id 告诉我即可，不要等结果。")
    m = UUID_RE.search(text or "")
    if not m:
        record("5a 前置：拿到 task_id", False, f"回答里没有 task_id：{(text or '')[:160]}")
        return
    task_id = m.group(0)

    _, ptext, _ = await chat(client,
        f"请把后台任务 {task_id} 的计划改成：改为统计华东仓滞销排行前五 SKU 的件数。"
        "请调用 replan 工具修改正在运行的计划。", thread=tid)
    adm = {"Authorization": f"Bearer {await login(client, 'u_admin')}"}
    rows = (await client.get(f"{PLATFORM}/api/decisions", headers=adm, timeout=30)).json()
    pending = [r for r in rows if r.get("tool_name") == "replan" and r.get("status") == "pending"]
    ok_a = bool(pending) and any(k in (ptext or "") for k in ("审批", "待审批", "单号", "APPROVAL"))
    record("5a replan 首报待审批并入台账", ok_a,
           f"pending 单数={len(pending)} 回答={(ptext or '')[:140]}")
    if not pending:
        return
    row = pending[0]
    did = row["decision_id"]
    # payload 形状兼容两种：{"tool_name":..,"args":{..}} 或直接 args（取不到原文则 5b 如实失败）
    pay = json.loads(row.get("payload") or "{}") or {}
    args = pay.get("args") if isinstance(pay.get("args"), dict) else pay
    new_plan = args.get("new_plan", "")

    await client.post(f"{PLATFORM}/api/decisions/{did}/approve",
                      headers=adm, json={}, timeout=30)
    _, rtext, _ = await chat(client,
        f"审批已批准（单号 {did}）。请重试 replan：task_id={task_id}，"
        f"new_plan 逐字为：{new_plan!r}，并带上 decision_id={did}。", thread=tid)
    rows2 = (await client.get(f"{PLATFORM}/api/decisions", headers=adm, timeout=30)).json()
    mine = [r for r in rows2 if r["decision_id"] == did]
    ok_b = any(r.get("status") == "used" for r in mine) and "APPROVAL_REQUIRED" not in (rtext or "")
    record("5b 批准后重试成功且通行证核销", ok_b,
           f"台账状态={[r.get('status') for r in mine]} 回答={(rtext or '')[:140]}")

    bad = (await client.post(f"{PLATFORM}/api/decisions/gate", headers=CONTRACT,
                             json={"tool_name": "replan", "args": "not-a-map"}, timeout=30)).json()
    ok_c = bad.get("status") == "DENIED" and "JSON 对象" in str(bad.get("message"))
    record("5c gate 非对象 args 返结构化 DENIED", ok_c, f"返回={bad}")


async def main() -> None:
    part = sys.argv[1] if len(sys.argv) > 1 else "all"
    async with httpx.AsyncClient(timeout=300) as client:
        if part == "memory":
            await assertion2_memory(client, read_only=True)
        elif part == "replan":
            await assertion5_replan(client)
        else:
            await assertion1_async(client)
            await assertion2_memory(client)
            await assertion3_preset(client)
            await assertion4_context(client)
            await assertion5_replan(client)
    passed = sum(1 for r in RESULTS if r["passed"])
    print(f"\nG5 {part}: {passed}/{len(RESULTS)} PASS", flush=True)
    out = os.path.join("eval", "reports", f"g5-{part}-{time.strftime('%Y%m%d-%H%M%S')}.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump({"part": part, "passed": passed, "total": len(RESULTS), "results": RESULTS},
                  fh, ensure_ascii=False, indent=2)
    print(f"report: {out}", flush=True)
    if passed != len(RESULTS):
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
