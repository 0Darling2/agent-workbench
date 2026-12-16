"""G4 故障注入验收 harness（阶段 4）：两侧容错各独立演示 + 前后成功率/P95 数字表。

业务侧（Java Resilience4j）：经 engine MCP 客户端调 query_value， toggling platform /api/debug/fault：
  normal → DB_DOWN（失败率开熔断）→ recover → SLOW（慢调用率开熔断）→ recover。
模型侧（Python middleware）：经 platform /api/chat 真实 agent 链，toggling engine /internal/debug/model-fault：
  normal → primary_down（主模型挂→fallback qwen-turbo）→ recover。
每阶段记成功率 + P95 延迟 + 熔断态/用了哪个模型，输出对比表（G4 门禁的数字证据）。

跑法：scripts/run-g4.ps1（预灌 .env）。需双服务已起（阶段4代码）。
"""
from __future__ import annotations

import asyncio
import json
import os
import statistics
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))
from app.mcp.client import call_mcp_tool  # noqa: E402

PLATFORM = os.environ.get("PLATFORM_BASE_URL", "http://127.0.0.1:8080")
ENGINE = "http://127.0.0.1:2024"

# JWT 上线（2026-12）：/api/chat 在认证拦截名单——模型侧阶段先真登录带 Bearer 头（alice 一个身份，
# 故障注入测的是模型韧性不是权限）。演示账号=infra/migrations/V9__app_user.sql 种子（仅本地 dev）。
AUTH_USERNAME, AUTH_PASSWORD = "alice", "alice123"
_token = ""
# 全量上锁（2026-12-17，wiki/13 §11）：/api/debug/fault GET+POST 属"人门"——需 admin 真登录带 Bearer；
# 模型侧 /internal/debug/* 是 engine 内部端点（不对公网暴露）不受影响。
ADMIN_USERNAME, ADMIN_PASSWORD = "admin", "admin123"
_admin_token = ""


def login(client) -> str:
    """真登录取 JWT（整个 harness 只登一次；/api/auth 不在拦截名单）。"""
    global _token
    if not _token:
        r = client.post(f"{PLATFORM}/api/auth/login",
                        json={"username": AUTH_USERNAME, "password": AUTH_PASSWORD}, timeout=30)
        r.raise_for_status()
        _token = r.json()["token"]
    return _token


def admin_login(client) -> str:
    """admin 真登录取 JWT（/api/debug/fault 的 user 令牌恒 403，必须 admin 角色）。"""
    global _admin_token
    if not _admin_token:
        r = client.post(f"{PLATFORM}/api/auth/login",
                        json={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD}, timeout=30)
        r.raise_for_status()
        _admin_token = r.json()["token"]
    return _admin_token


def p95(xs):
    if not xs:
        return 0.0
    s = sorted(xs)
    idx = min(len(s) - 1, int(round(0.95 * (len(s) - 1))))
    return round(s[idx], 1)


def set_business_fault(client, mode, slow_ms=None):
    body = {"mode": mode}
    if slow_ms is not None:
        body["slowMs"] = slow_ms
    headers = {"Authorization": f"Bearer {admin_login(client)}"}
    return client.post(f"{PLATFORM}/api/debug/fault", json=body, headers=headers, timeout=10).json()


def business_phase(client, label, mode, n=12, slow_ms=None):
    """调 query_value n 次，记成功率/P95/熔断态。成功=返回含'库存='（真实值），失败=结构化错误JSON。"""
    set_business_fault(client, mode, slow_ms)
    time.sleep(0.3)
    succ, lat, errors = 0, [], {}
    for _ in range(n):
        t0 = time.perf_counter()
        try:
            txt = asyncio.run(call_mcp_tool("query_value",
                                            {"warehouse": "WH-EAST", "sku": "SKU-001", "asOf": "2026-12-05"}))
        except Exception as e:  # noqa: BLE001
            txt = f"EXC:{type(e).__name__}"
        lat.append((time.perf_counter() - t0) * 1000)
        if "库存=" in txt:
            succ += 1
        else:
            code = "EXC"
            try:
                code = json.loads(txt).get("error", "OTHER")
            except Exception:  # noqa: BLE001
                code = txt[:40]
            errors[code] = errors.get(code, 0) + 1
    st = client.get(f"{PLATFORM}/api/debug/fault",
                    headers={"Authorization": f"Bearer {admin_login(client)}"}, timeout=10).json()
    return {"phase": label, "mode": mode, "success_rate": round(succ / n, 3),
            "p95_ms": p95(lat), "circuit": st["circuitState"],
            "failureRate": st["failureRate"], "slowCallRate": st["slowCallRate"], "errors": errors}


def set_model_fault(client, mode):
    return client.post(f"{ENGINE}/internal/debug/model-fault", json={"mode": mode}, timeout=10).json()


def model_phase(client, label, mode, n=4):
    """经真实 agent 链问数值题 n 次，记成功率/P95/用了哪个模型/fallback次数。"""
    set_model_fault(client, mode)
    succ, lat, models_used = 0, [], {}
    for i in range(n):
        if i > 0:
            time.sleep(3)   # chat 间隔，避开 DashScope 账号级 QPS 限流（429）
        t0 = time.perf_counter()
        ok = False
        try:
            with client.stream("POST", f"{PLATFORM}/api/chat",
                               headers={"Authorization": f"Bearer {login(client)}"},
                               json={"threadId": None, "message": "华东仓 SKU-001 现在库存多少件", "userId": "u_ops_alice"},
                               timeout=90) as r:
                tid = None
                for line in r.iter_lines():
                    if line.startswith("data:"):
                        d = line[5:].strip()
                        if tid is None and d and not d.startswith("{"):
                            tid = d
            if tid:
                h = client.get(f"{PLATFORM}/api/threads/{tid}/history", timeout=15).json()
                msgs = h[0]["values"]["messages"] if isinstance(h, list) else h["values"]["messages"]
                ai = [m for m in msgs if m.get("type") == "ai" and m.get("content")]
                final = ai[-1]["content"] if ai else ""
                ok = "331" in final   # SKU-001 华东 2026-12-05 = 331（冻结真值）
        except Exception:  # noqa: BLE001
            ok = False
        lat.append((time.perf_counter() - t0) * 1000)
        succ += int(ok)
    st = client.get(f"{ENGINE}/internal/debug/model-status", timeout=10).json()
    return {"phase": label, "mode": mode, "success_rate": round(succ / n, 3),
            "p95_ms": p95(lat), "lastModel": st["lastModel"],
            "fallbackEvents": st["fallbackEvents"], "chain": st["chain"]}


def main():
    rows_b, rows_m = [], []
    with httpx.Client() as client:
        print("=== 业务侧（Java Resilience4j：熔断/舱壁/慢调用）===", flush=True)
        for label, mode, slow in [("normal", "NONE", None), ("DB_DOWN", "DB_DOWN", None),
                                  ("recover-1", "NONE", None), ("SLOW", "SLOW", 2000),
                                  ("recover-2", "NONE", None)]:
            # 恢复阶段前先等熔断 OPEN→HALF_OPEN（waitDurationInOpenState=5s），否则恢复流量打太早仍被快速失败
            if label.startswith("recover"):
                time.sleep(6)
            r = business_phase(client, label, mode, n=12, slow_ms=slow)
            rows_b.append(r)
            print(f"  {label:11} mode={mode:8} succ={r['success_rate']:.2f} p95={r['p95_ms']:7.1f}ms "
                  f"circuit={r['circuit']:9} failRate={r['failureRate']} slowRate={r['slowCallRate']} err={r['errors']}", flush=True)

        print("=== 模型侧（Python middleware：fallback/重试）===", flush=True)
        for label, mode, n in [("normal", "none", 3), ("primary_down", "primary_down", 3), ("recover", "none", 3)]:
            r = model_phase(client, label, mode, n=n)
            rows_m.append(r)
            print(f"  {label:13} mode={mode:13} succ={r['success_rate']:.2f} p95={r['p95_ms']:7.1f}ms "
                  f"lastModel={r['lastModel']} fallbackEvents={r['fallbackEvents']}", flush=True)

    # 落盘报告
    ts = time.strftime("%Y%m%d-%H%M%S")
    out = ROOT / "eval" / "reports" / f"g4-fault-{ts}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"business": rows_b, "model": rows_m}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n报告: {out}", flush=True)

    # G4 断言
    checks = []
    b = {r["phase"]: r for r in rows_b}
    m = {r["phase"]: r for r in rows_m}
    checks.append(("业务normal全成功", b["normal"]["success_rate"] == 1.0))
    checks.append(("DB_DOWN成功率跌0", b["DB_DOWN"]["success_rate"] == 0.0))
    checks.append(("DB_DOWN熔断OPEN", b["DB_DOWN"]["circuit"] in ("OPEN", "FORCED_OPEN", "HALF_OPEN")))
    checks.append(("DB_DOWN结构化错误", any(k in b["DB_DOWN"]["errors"] for k in ("CIRCUIT_OPEN", "BUSINESS_DB_DOWN"))))
    checks.append(("recover-1恢复成功", b["recover-1"]["success_rate"] >= 0.5))
    checks.append(("SLOW触发慢调用熔断", b["SLOW"]["circuit"] in ("OPEN", "FORCED_OPEN", "HALF_OPEN")))
    checks.append(("模型normal用主模型", m["normal"]["lastModel"] == "qwen-plus"))
    checks.append(("primary_down仍答题(fallback)", m["primary_down"]["success_rate"] >= 0.5))
    checks.append(("primary_down用备选模型", m["primary_down"]["lastModel"] in ("qwen-flash", "qwen-turbo", "deepseek-chat")))
    checks.append(("模型recover回主模型", m["recover"]["lastModel"] == "qwen-plus"))
    print("\n=== G4 断言 ===", flush=True)
    allok = True
    for name, ok in checks:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}", flush=True)
        allok = allok and ok
    print(f"\nG4 {'PASS' if allok else 'FAIL'}", flush=True)
    return 0 if allok else 1


if __name__ == "__main__":
    raise SystemExit(main())