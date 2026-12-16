"""核销并发双花测试（验证 ApprovalService compare-and-set 修复，用户裁决"修" m03625）。

场景：同一张已批准通行证，5 个并发 create_ticket 同时核销。
期望：恰好 1 个成功建单，4 个被拒（防并发双花）；ticket 表只多 1 行。
修复前：check-then-act 竞态会让多个同时读到 approved/未核销 → 双双核销成功（双花）。
"""
import asyncio
import json
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))
from app.mcp.client import call_mcp_tool, fetch_approval_token  # noqa: E402

PLATFORM = "http://127.0.0.1:8080"
ARGS = {"title": "并发双花测试工单", "description": "concurrency race test", "priority": "low", "requester": "u_ops_alice"}


async def main():
    async with httpx.AsyncClient(timeout=60) as client:
        # 1 无 token 调用 → 登记 pending 决策
        r = await call_mcp_tool("create_ticket", ARGS)
        d = json.loads(r)
        assert d.get("status") == "APPROVAL_REQUIRED", f"expected approval required, got {r}"
        decision_id = d["decision_id"]
        print("decision_id =", decision_id)

        # 2 人工批准（全量上锁后 approve 属"人门"：需 admin 真登录令牌，演示账号=V9 种子）
        lr = await client.post(f"{PLATFORM}/api/auth/login",
                               json={"username": "admin", "password": "admin123"})
        lr.raise_for_status()
        ap = await client.post(f"{PLATFORM}/api/decisions/{decision_id}/approve",
                               headers={"Authorization": f"Bearer {lr.json()['token']}"},
                               json={})
        ap.raise_for_status()
        # 3 取一次通行证（5 个并发共用同一张）
        token = await fetch_approval_token(decision_id)
        assert token, "no token"
        print("token fetched, firing 5 concurrent create_ticket with SAME token...")

        # 4 五个并发核销
        async def one(i):
            try:
                return await call_mcp_tool("create_ticket", {**ARGS, "approvalToken": token})
            except Exception as e:  # noqa: BLE001
                return f"EXC:{e}"

        results = await asyncio.gather(*[one(i) for i in range(5)])

    def is_success(r):
        # create_ticket 成功返回 JSON {"status":"CREATED","ticket_no":"TK-..."}，不是裸 TK- 串
        if not isinstance(r, str):
            return False
        try:
            j = json.loads(r)
            return j.get("status") == "CREATED" or "ticket_no" in j
        except (ValueError, AttributeError):
            return r.startswith("TK-")

    ok = [r for r in results if is_success(r)]
    rejected = [r for r in results if not is_success(r)]
    print("\n=== results ===")
    for i, r in enumerate(results):
        print(f"  [{i}] {str(r)[:90]}")
    print(f"\nsuccess(TK-)={len(ok)}  rejected={len(rejected)}")

    # 5 库核实：只多 1 行（用 psql 在外部核，这里断言成功数）
    assert len(ok) == 1, f"DOUBLE-SPEND! {len(ok)} tickets created with one token (expected exactly 1)"
    print("PASS: exactly 1 ticket created, 4 rejected (no double-spend)")


if __name__ == "__main__":
    asyncio.run(main())