"""G6 端到端验收（阶段 6 · 沙箱交付）。

一条真实研究请求 → 沙箱出 Excel/PDF → 平台校验入库 → 未发布不可下载 →
人工批准 → 发布 → 签名链接真能下载且字节一致 → 沙箱超时防护可演示。

用法：uv run --project engine python scripts/g6_flow.py
断言全部走**线上同路**（platform /api/chat 真实 agent 链），只有故障注入段直接打工具层
（与 G4 同做法：注入是演示防护，不是评测能力）。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
PLATFORM = "http://127.0.0.1:8080"
ENGINE = "http://127.0.0.1:2024"
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
RESULTS: list[dict] = []

# JWT 上线（2026-12）：/api/chat 在认证拦截名单——harness 先真登录带 Bearer 头（与门户同路）。
# G6 全程 alice 一个身份（交付物链路按 thread/group 走，不涉跨用户）；演示账号=V9 种子（仅本地 dev）。
AUTH_USERNAME, AUTH_PASSWORD = "alice", "alice123"
_token: str = ""
# 全量上锁（2026-12-17，wiki/13 §11）：approve 属"人门"，需 admin 令牌（alice 令牌恒 403）。
ADMIN_USERNAME, ADMIN_PASSWORD = "admin", "admin123"
_admin_token: str = ""


async def login(client: httpx.AsyncClient) -> str:
    """真登录取 JWT（整个流程只登一次；/api/auth 不在拦截名单）。"""
    global _token
    if not _token:
        r = await client.post(f"{PLATFORM}/api/auth/login",
                              json={"username": AUTH_USERNAME, "password": AUTH_PASSWORD}, timeout=30)
        r.raise_for_status()
        _token = r.json()["token"]
    return _token


async def admin_login(client: httpx.AsyncClient) -> str:
    """admin 真登录取 JWT（人门端点：审批/台账/启停/故障注入/用户管理）。"""
    global _admin_token
    if not _admin_token:
        r = await client.post(f"{PLATFORM}/api/auth/login",
                              json={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD}, timeout=30)
        r.raise_for_status()
        _admin_token = r.json()["token"]
    return _admin_token


def record(name: str, passed: bool, detail: str) -> None:
    RESULTS.append({"name": name, "passed": bool(passed), "detail": detail})
    print(f"[{'PASS' if passed else 'FAIL'}] {name} :: {detail}", flush=True)


async def chat(client: httpx.AsyncClient, message: str, thread: str | None = None) -> tuple[str, str, float]:
    """走线上同路发一轮：POST /api/chat(SSE) 拿 thread_id → GET history 取末条 ai。"""
    body = {"message": message, "userId": "u_ops_alice", "preset": "opsintel"}
    if thread:
        body["threadId"] = thread
    t0 = time.time()
    tid = thread or ""
    token = await login(client)   # JWT：Bearer 头进 /api/chat（body userId 仅 auth 关闭时回退用）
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


async def tool_messages(client: httpx.AsyncClient, tid: str) -> list[str]:
    """取本会话所有工具返回文本（找 build_report 的 report_group / publish 的审批单号）。"""
    hist = (await client.get(f"{PLATFORM}/api/threads/{tid}/history", timeout=60)).json()
    out = []
    if isinstance(hist, list) and hist:
        for m in (hist[0].get("values") or {}).get("messages") or []:
            if m.get("type") == "tool":
                c = m.get("content")
                out.append(c if isinstance(c, str) else json.dumps(c, ensure_ascii=False))
    return out


async def main() -> int:
    async with httpx.AsyncClient(timeout=300) as client:
        # ---------- 断言1：一条真实请求产出 xlsx+pdf 并过平台校验 ----------
        tid, answer, latency = await chat(
            client,
            "请出一份华东仓 SKU-001 的库存与周转分析报告，要 Excel 和 PDF 两种格式。"
            "先用工具查 2026-12-05 的库存件数与周转天数，再把查到的数值写进报告表格，最后生成文件。")
        tools = await tool_messages(client, tid)
        group = ""
        for t in tools:
            if "report_group" in t:
                m = UUID_RE.search(t)
                if m:
                    group = m.group(0)
                    break
        rows = []
        if group:
            rows = (await client.get(f"{PLATFORM}/api/artifacts", params={"group": group}, timeout=60)).json()
        kinds = sorted(r["kind"] for r in rows)
        verified = all(r["status"] == "verified" for r in rows) and len(rows) == 2
        record("1 生成并过校验", bool(group) and kinds == ["pdf", "xlsx"] and verified,
               f"group={group[:8]} kinds={kinds} status={[r['status'] for r in rows]} 前台耗时={latency:.1f}s")
        if not group:
            print("无法继续：未拿到 report_group。工具返回片段：", [t[:200] for t in tools][-3:])
            return _finish()

        aid_pdf = next(r["artifact_id"] for r in rows if r["kind"] == "pdf")
        sha_pdf = next(r["sha256"] for r in rows if r["kind"] == "pdf")

        # ---------- 断言2：未发布不可下载 / 伪造 token 被拒 ----------
        r_no = await client.get(f"{PLATFORM}/api/artifacts/{aid_pdf}/download", timeout=60)
        r_fake = await client.get(f"{PLATFORM}/api/artifacts/{aid_pdf}/download",
                                  params={"token": "ZmFrZQ.ZmFrZQ"}, timeout=60)
        record("2 未发布/伪造令牌被拒", r_no.status_code == 403 and r_fake.status_code == 403,
               f"无令牌={r_no.status_code} 伪造={r_fake.status_code}")

        # ---------- 断言3：发布必须经人工批准 ----------
        r_req = await client.post(f"{PLATFORM}/api/artifacts/{group}/publish",
                                  json={"requested_by": "u_ops_alice"}, timeout=60)
        req = r_req.json()
        decision_id = req.get("decision_id", "")
        record("3 发布需审批", req.get("status") == "APPROVAL_REQUIRED" and bool(decision_id),
               f"status={req.get('status')} decision={decision_id[:8]}")
        if not decision_id:
            return _finish()

        # ---------- 断言4：批准后真能下载且字节一致 ----------
        await client.post(f"{PLATFORM}/api/decisions/{decision_id}/approve",
                          headers={"Authorization": f"Bearer {await admin_login(client)}"},
                          json={}, timeout=60)
        r_pub = await client.post(f"{PLATFORM}/api/artifacts/{group}/publish",
                                  json={"requested_by": "u_ops_alice", "decision_id": decision_id}, timeout=60)
        pub = r_pub.json()
        links = pub.get("downloads", [])
        pdf_link = next((d["download_url"] for d in links if d["kind"] == "pdf"), "")
        ok_bytes = False
        got_sha = ""
        if pdf_link:
            r_dl = await client.get(f"{PLATFORM}{pdf_link}", timeout=120)
            if r_dl.status_code == 200:
                got_sha = hashlib.sha256(r_dl.content).hexdigest()
                ok_bytes = got_sha == sha_pdf and r_dl.content.startswith(b"%PDF-")
        record("4 批准后可下载且完整", pub.get("status") == "PUBLISHED" and ok_bytes,
               f"status={pub.get('status')} 下载sha匹配={ok_bytes} 大小={len(r_dl.content) if pdf_link else 0}")

        # ---------- 断言5：交付物内容可用（不是空壳） ----------
        # 为什么加这条：首版 G6 五条全绿，但下载下来的 Excel 只有"标题+参考日"两行——
        #   流水线通了、报告是空的。"过校验"必须意味着"是份能用的交付物"。
        # 证据取**真正下载到的字节**（不是读磁盘），与用户拿到的东西完全一致。
        xlsx_link = next((d["download_url"] for d in links if d["kind"] == "xlsx"), "")
        sheets_info: list = []
        has_data = False
        has_tool_value = False
        if xlsx_link:
            r_x = await client.get(f"{PLATFORM}{xlsx_link}", timeout=120)
            if r_x.status_code == 200:
                import io

                import openpyxl
                wb = openpyxl.load_workbook(io.BytesIO(r_x.content))
                for ws in wb.worksheets:
                    body = [[c.value for c in row] for row in ws.iter_rows(min_row=2)]
                    nums = [v for row in body for v in row if isinstance(v, (int, float))]
                    sheets_info.append((ws.title, ws.max_row))
                    if ws.title != "概览" and body and nums:
                        has_data = True
                        # 331 = 华东仓 SKU-001 在 2026-12-05 的真实库存（取数工具返回的值）
                        if any(abs(v - 331) < 0.01 for v in nums):
                            has_tool_value = True
        record("5 交付物内容可用（含数据表与工具真值）", has_data and has_tool_value,
               f"sheets={sheets_info} 有数据表={has_data} 含工具真值331={has_tool_value}")

        # ---------- 断言6：沙箱超时防护可演示（走线上同路） ----------
        # 为什么不在本进程直接调工具：故障状态是**进程内**的模块级变量，
        # harness 与 engine 是两个进程，本地 set_fault 影响不到服务端（首跑就这么假失败过）。
        # 正确做法：HTTP 打开服务端故障开关 → 真实对话触发 build_report → 看它是否被强杀。
        await client.post(f"{ENGINE}/internal/debug/sandbox-fault", json={"mode": "timeout"}, timeout=60)
        t0 = time.time()
        tid5, answer5, _ = await chat(
            client, "请再出一份华南仓 SKU-002 的库存报告，Excel 和 PDF 都要，现在就生成文件。")
        elapsed = time.time() - t0
        tools5 = await tool_messages(client, tid5)
        await client.post(f"{ENGINE}/internal/debug/sandbox-fault", json={"mode": "none"}, timeout=60)
        health = (await client.get(f"{ENGINE}/ok", timeout=30)).json()
        timed_out = any("SANDBOX_TIMEOUT" in t for t in tools5)
        record("6 沙箱超时强杀且引擎不崩",
               timed_out and elapsed >= 25 and health.get("ok") is True,
               f"耗时={elapsed:.1f}s 工具报超时={timed_out} 引擎健康={health.get('ok')}")

        # ---------- 断言7：审计台账与交付物对得上账（档1.5，裁决 m11381 新增） ----------
        # 为什么放最后：前 6 条已经真跑过至少两次渲染（断言1 成功出产物、断言6 超时被杀），
        # 台账必须两笔都在——成功那笔用**下载到的产物 sha256** 对账（记的就是交付的），
        # 失败那笔必须有 error=SANDBOX_TIMEOUT。只记成功不记失败的账本不是账本。
        # dev 形态断言：台账文件与 harness 同机（部署形态的台账在容器卷里，档2 已另行实证）。
        audit_path = ROOT / "engine" / ".sandbox" / "audit.jsonl"
        ok7, detail7 = False, "台账文件不存在"
        if audit_path.exists():
            records = [json.loads(line) for line in
                       audit_path.read_text(encoding="utf-8").splitlines() if line.strip()]
            delivered = next((r for r in records
                              if any(f.get("sha256") == sha_pdf for f in r.get("files", []))), None)
            timeout_logged = any(r.get("ok") is False and r.get("error") == "SANDBOX_TIMEOUT"
                                 for r in records)
            ok7 = delivered is not None and delivered.get("ok") is True and timeout_logged
            detail7 = (f"台账{len(records)}行 交付物sha对账={delivered is not None} "
                       f"超时失败入账={timeout_logged}")
        record("7 审计台账与产物对账（成败都入账）", ok7, detail7)

    return _finish()


def _finish() -> int:
    passed = sum(1 for r in RESULTS if r["passed"])
    total = len(RESULTS)
    print(f"\nG6: {passed}/{total} PASS", flush=True)
    out = ROOT / "eval" / "reports"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"g6-{time.strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps({"passed": passed, "total": total, "results": RESULTS},
                               ensure_ascii=False, indent=2), encoding="utf-8")
    print("report:", path)
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))