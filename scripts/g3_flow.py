"""G3 验收流程（阶段 3）：经 engine 工具层驱动「MCP 工单 + Decision Gate 审批 + 注册中心启停」。

跑法：scripts/g3-check.ps1（先预灌 engine/.env 再 uv run 本脚本）。三组断言全过 → exit 0。
为什么用 engine 的 create_ticket 工具而不是直接打 platform REST：要验的正是"agent 调的那个工具"
  经 MCP 跨服务建单 + 审批闭环，走真实工具层才算数（与 G1/G2 验收同哲学：验行为不验零件）。
断言1 审批建单：首次无 token→APPROVAL_REQUIRED；人工批准；带 decision_id 同参重试→CREATED；可查；台账 used。
断言2 绕审批必败：伪造 token / 复用已核销决策 / 篡改参数（批A做B）三种攻击都拒绝，ticket 表零写入。
断言3 注册中心启停：停用 create_ticket→platform 暴露面与 engine 工具面同步消失；恢复后回来。
"""

import asyncio
import json
import os
import sys
from pathlib import Path

import httpx

# 把 engine/ 加进 sys.path，使本脚本（位于 scripts/）能导入 app 包——与 cwd 无关，store.py 内部用绝对路径。
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engine"))

PLATFORM = os.environ.get("PLATFORM_BASE_URL", "http://127.0.0.1:8080")
ENGINE = "http://127.0.0.1:2024"

# 全量上锁（2026-12-17，wiki/13 §11）：approve / 台账 / 启停是"人门"（admin 真登录带 Bearer）；
# token / exposed / gate 是"机器门"（契约② X-Contract-Version=1）。演示账号=V9 种子（仅本地 dev）。
CONTRACT = {"X-Contract-Version": "1"}
ADMIN_ACCOUNT = ("admin", "admin123")


async def admin_headers(http: httpx.AsyncClient) -> dict:
    """人门端点真登录取 admin 令牌（与门户/评测同路，不开后门）。"""
    r = await http.post(f"{PLATFORM}/api/auth/login",
                        json={"username": ADMIN_ACCOUNT[0], "password": ADMIN_ACCOUNT[1]})
    r.raise_for_status()
    return {"Authorization": f"Bearer {r.json()['token']}"}

# 导入 agent 真正使用的工具（会连带加载 RAG 索引，与评测脚本同路径）。
from app.tools import create_ticket, get_ticket, list_tickets  # noqa: E402
from app.mcp.client import call_mcp_tool  # noqa: E402

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond)))
    print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f" | {detail}" if detail else ""))


def _json(text):
    try:
        return json.loads(text)
    except Exception:
        return {"_raw": text}


async def main():
    async with httpx.AsyncClient(timeout=20) as http:
        adm = await admin_headers(http)   # 全量上锁后：审批/台账/启停需 admin 令牌
        # ---------- 断言1：审批流建单 ----------
        args = {"title": "G3验收工单", "description": "验证 MCP+审批闭环",
                "priority": "high", "requester": "u_ops_alice"}
        r1 = _json(await create_ticket.ainvoke(dict(args)))
        did = r1.get("decision_id")
        check("1a 首次调用返回待审批", r1.get("status") == "APPROVAL_REQUIRED" and did,
              f"status={r1.get('status')} decision_id={did}")

        ap = await http.post(f"{PLATFORM}/api/decisions/{did}/approve",
                             headers=adm, json={})
        check("1b 人工批准成功", ap.status_code == 200 and ap.json().get("status") == "approved",
              ap.text[:100])

        r2 = _json(await create_ticket.ainvoke({**args, "decision_id": did}))
        ticket_no = r2.get("ticket_no")
        check("1c 带决策号同参重试建单", r2.get("status") == "CREATED" and ticket_no,
              f"status={r2.get('status')} ticket_no={ticket_no}")

        r3 = _json(await get_ticket.ainvoke({"ticket_no": ticket_no}))
        check("1d 工单可查且状态 open", r3.get("ticket_no") == ticket_no and r3.get("status") == "open",
              f"status={r3.get('status')}")

        led = await http.get(f"{PLATFORM}/api/decisions", headers=adm)
        row = next((x for x in led.json() if x.get("decision_id") == did), {})
        check("1e 台账核销为 used", row.get("status") == "used" and row.get("used_at"),
              f"status={row.get('status')} decided_by={row.get('decided_by')}")

        # ---------- 断言2：绕审批必败（ticket 表零写入） ----------
        before = _json(await list_tickets.ainvoke({"status": ""}))
        n_before = len(before) if isinstance(before, list) else -1

        # 2a 伪造 token：直接打 MCP create_ticket，HMAC 验签必败（参数名照 platform schema 用 camelCase）
        forged = await call_mcp_tool("create_ticket", {**args, "approvalToken": "forged.token.xxx"})
        check("2a 伪造通行证被拒", ("错误" in forged or "error" in forged.lower()
              or "Security" in forged or "验签" in forged or "非法" in forged or "invalid" in forged.lower()),
              forged[:100])

        # 2b 复用已核销决策：D1 已 used，取令牌应失败 → 包装工具如实报错，不建单
        reuse = await create_ticket.ainvoke({**args, "decision_id": did})
        check("2b 复用已核销决策被拒", "失败" in reuse or "CREATED" not in reuse, reuse[:100])

        # 2c 篡改参数（批A做B）：为 args 申请并批准 D2，取真 token，但用不同 title 调用 → 摘要不符被拒
        d2 = _json(await create_ticket.ainvoke(dict(args))).get("decision_id")
        await http.post(f"{PLATFORM}/api/decisions/{d2}/approve", headers=adm, json={})
        tok = (await http.get(f"{PLATFORM}/api/decisions/{d2}/token", headers=CONTRACT)).json()["token"]
        tampered = await call_mcp_tool("create_ticket",
                                       {**args, "title": "被篡改的标题", "approvalToken": tok})
        check("2c 篡改参数(批A做B)被拒", ("错误" in tampered or "error" in tampered.lower()
              or "Security" in tampered or "摘要" in tampered or "不符" in tampered or "mismatch" in tampered.lower()),
              tampered[:100])

        after = _json(await list_tickets.ainvoke({"status": ""}))
        n_after = len(after) if isinstance(after, list) else -1
        check("2d 三种攻击后工单数不变", n_before == n_after and n_before >= 1,
              f"before={n_before} after={n_after}")

        # ---------- 断言3：注册中心启停同步 ----------
        off = await http.post(f"{PLATFORM}/api/registry/create_ticket/enabled",
                              headers=adm, json={"enabled": False})
        check("3a 停用 create_ticket 成功", off.status_code == 200, off.text[:100])
        # platform 会 fire-forget 推送 reload；这里再显式刷一次保证确定性
        await http.post(f"{ENGINE}/internal/registry/reload")
        exposed = (await http.get(f"{PLATFORM}/api/registry/exposed", headers=CONTRACT)).json()
        engine_tools = (await http.get(f"{ENGINE}/internal/tools")).json()
        check("3b platform 暴露面已无 create_ticket", "create_ticket" not in exposed, str(exposed))
        check("3c engine 工具面同步消失", "create_ticket" not in engine_tools.get("enabled_mcp_tools", []),
              str(engine_tools.get("enabled_mcp_tools")))

        # 恢复（清理，避免影响后续演示）
        await http.post(f"{PLATFORM}/api/registry/create_ticket/enabled",
                        headers=adm, json={"enabled": True})
        await http.post(f"{ENGINE}/internal/registry/reload")
        back = (await http.get(f"{ENGINE}/internal/tools")).json()
        check("3d 恢复后工具面回来", "create_ticket" in back.get("enabled_mcp_tools", []),
              str(back.get("enabled_mcp_tools")))

    passed = sum(1 for _, ok in _results if ok)
    total = len(_results)
    print(f"\n==== G3 结果：{passed}/{total} 断言通过 ====")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))