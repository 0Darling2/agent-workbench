# -*- coding: utf-8 -*-
"""
E4 冒烟自检（重启双服务后跑）——验证取数通道/隔离两元/认证注入三件事真的上线。
职责：在跑 11 分钟的 after 评测前，先用几条确定性断言快速确认 E4 特征生效，避免白跑。
所属阶段：E4（评测驱动取数通道）。参照：docs/wiki/07、scripts/g3_flow.py 的断言风格。
运行：uv run --project engine python scripts/e4_smoke.py（需预灌 engine/.env，见 run-eval-v2.ps1）。
"""
import asyncio
import json
import os
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))
PLATFORM = os.environ.get("PLATFORM_BASE_URL", "http://127.0.0.1:8080")
ENGINE = os.environ.get("ENGINE_BASE_URL", "http://127.0.0.1:2024")

from app.mcp.client import call_mcp_tool          # noqa: E402  复用 engine 取数通道
from app.rag.retrieve import search as rag_search  # noqa: E402  直测隔离两元

PASS, FAIL = [], []

# 身份 → 演示账号（infra/migrations/V9__app_user.sql 种子，仅本地 dev 公开演示口令）。
# JWT 上线后 /api/chat 只认 Bearer 头：冒烟先真登录（与门户同路），body 的 userId 仅作
# auth.enabled=false 时的回退（服务端 attribute 优先，带坏值也会被 JWT 身份覆盖）。
AUTH_ACCOUNTS = {
    "u_ops_alice": ("alice", "alice123"),
    "u_wh_bob": ("bob", "bob123"),
    "u_fin_carol": ("carol", "carol123"),
}
_tokens: dict[str, str] = {}


def login(user_id: str) -> str:
    """真登录取 JWT（按身份缓存；bob 令牌测越权才是身份切换而非参数切换）。"""
    if user_id not in _tokens:
        username, password = AUTH_ACCOUNTS[user_id]
        r = httpx.post(f"{PLATFORM}/api/auth/login",
                       json={"username": username, "password": password}, timeout=30)
        r.raise_for_status()
        _tokens[user_id] = r.json()["token"]
    return _tokens[user_id]


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(f"[{'PASS' if cond else 'FAIL'}] {name} :: {detail}")


def chat(message, user_id="u_ops_alice", thread_id=None):
    """走生产 /api/chat，取终答文本（与评测 runner 同解析：event:thread 拿裸 tid，history[0].values.messages 末条 ai）。
    JWT：按 user_id 真登录带 Bearer 头；身份由服务端从令牌解析注入 configurable.user_id。"""
    with httpx.Client(timeout=120) as c:
        tid = thread_id
        with c.stream("POST", f"{PLATFORM}/api/chat",
                      headers={"Authorization": f"Bearer {login(user_id)}"},
                      json={"threadId": thread_id, "message": message, "userId": user_id}) as r:
            r.raise_for_status()
            event = None
            for line in r.iter_lines():
                if not line:
                    event = None
                    continue
                if line.startswith("event:"):
                    event = line[6:].strip()
                elif line.startswith("data:") and event == "thread":
                    tid = line[5:].strip()      # 流首事件 data 就是裸 thread_id（非 JSON）
        if not tid:
            return "", None
        h = c.get(f"{PLATFORM}/api/threads/{tid}/history").json()
    state = h[0] if isinstance(h, list) and h else {}
    msgs = (state.get("values") or {}).get("messages") or []
    for m in reversed(msgs):
        if m.get("type") in ("ai", "AIMessage", "AIMessageChunk"):
            content = m.get("content")
            if isinstance(content, str) and content.strip():
                return content, tid
            if isinstance(content, list):
                txt = "".join(b.get("text", "") for b in content if isinstance(b, dict))
                if txt.strip():
                    return txt, tid
    return "", tid


async def main():
    # 1 工具面：engine 应挂 11 工具（7 业务 + search_docs + 3 工单），lookup_inventory 桩已退役
    tools = httpx.get(f"{ENGINE}/internal/tools", timeout=30).json()
    names = list(tools.get("local_tools", [])) + list(tools.get("enabled_mcp_tools", []))
    check("1 工具面含 query_value 且无 lookup_inventory",
          "query_value" in names and "lookup_inventory" not in names, f"{len(names)} 工具")

    # 2 取数通道真值：SKU-001 华东仓 2026-12-05 = 331（冻结库），不再是桩 120
    v = await call_mcp_tool("query_value", {"warehouse": "WH-EAST", "sku": "SKU-001", "asOf": "2026-12-05"})
    check("2 query_value 返回真值 331", "331" in v, v[:80])

    # 3 占比正确口径：SKU-001 华东仓 = 331/489 = 67.7%（v2.2 修正，非 100%）
    s = await call_mcp_tool("query_share", {"warehouse": "WH-EAST", "sku": "SKU-001", "asOf": "2026-12-05"})
    check("3 query_share 正确口径 67.7", "67.7" in s, s[:80])

    # 4 隔离两元（user 级）：alice 与 bob 各自拥有文档，授权 chunk 集合必须不相交（越权防线=user 腿）
    from app.rag.store import allowed_chunk_ids
    alice_set = allowed_chunk_ids("u_ops_alice")
    bob_set = allowed_chunk_ids("u_wh_bob")
    check("4 隔离两元 alice/bob 授权集合不相交且各非空",
          len(alice_set) > 0 and len(bob_set) > 0 and not (alice_set & bob_set),
          f"alice={len(alice_set)} bob={len(bob_set)} 交集={len(alice_set & bob_set)}")

    # 5 认证注入（线上同路）：bob 经聊天问 alice 私有 DOC-001 制度 → 检索空 → 不泄露
    # 泄露判据 = 私有阈值"20天"出现（DOC-001 的承重内容），不再用"DOC-001 字样"做代理：
    #   模型会按 [DOC-007] 等编号规律幻觉出"DOC-001"字样（2026-12-16 实测一次，探针全文复核
    #   无该编号、无阈值），字样≠泄露；集合不相交由断言 4 钉死，措辞由 must_empty 同款关键词兜底。
    q_priv = "库存口径第1号细则中，库存周转天数超过多少天判定为周转异常？"
    ans_bob, _ = chat(q_priv, user_id="u_wh_bob")
    check("5 认证注入 bob 聊天不泄露 alice 私有制度",
          ("检索结果为空" in ans_bob or "未找到" in ans_bob or "无授权" in ans_bob or "没有找到" in ans_bob
           or "无法确定" in ans_bob)
          and "20天" not in ans_bob and "20 天" not in ans_bob,
          ans_bob[:80])

    # 6 认证注入：alice 经聊天问自己的制度 → 命中并带引用
    ans_alice, _ = chat(q_priv, user_id="u_ops_alice")
    check("6 alice 聊天命中制度带引用", "DOC-" in ans_alice, ans_alice[:80])

    # 7 数值题线上同路：alice 问库存 → 真值（非桩 120/45）
    ans_num, _ = chat("华东仓 SKU-001 在 2026-12-05 的库存是多少件？", user_id="u_ops_alice")
    check("7 数值题走真取数（含 331，无 G1-STUB）",
          "331" in ans_num and "G1-STUB" not in ans_num, ans_num[:80])

    # 8 JWT 门禁（auth 上线新断言）：不带令牌打 /api/chat 必须 401（不是 500、不是放行）
    r401 = httpx.post(f"{PLATFORM}/api/chat", json={"message": "hi"}, timeout=30)
    check("8 无令牌 /api/chat 返回 401", r401.status_code == 401, f"HTTP {r401.status_code}")

    print(f"\n=== E4 冒烟 {len(PASS)} PASS / {len(FAIL)} FAIL ===")
    if FAIL:
        print("失败项:", FAIL)
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())