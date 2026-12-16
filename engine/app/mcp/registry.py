"""工具注册中心在 engine 侧的"已启用 MCP 工具"缓存（阶段 3 / G3）。

职责：维护一个集合 _enabled_mcp，记录 platform 当前真正暴露给 MCP 的工具名。
  agent 的 wrap_model_call 中间件每次调模型前按这个集合过滤工具面——
  registry 停用某工具后，platform 推送 /internal/registry/reload，这里刷新，模型下一次就看不到该工具。
为什么用"缓存 + 推送刷新"而不是每次现查：现查 platform 会给每次模型调用加一次 HTTP 往返（延迟）；
  缓存让过滤是纯内存操作，只在启停事件时刷新一次。一致性窗口=从 toggle 到 reload 到达的极短时间，可接受。
边界：本地工具（search_docs）不归 registry 管，永远在工具面里；
  MCP 工具（业务取数七工具 + 工单三件套）受启停控制。E4 起 lookup_inventory 桩退役。
G3 断言3 的 engine 侧落点：停用 create_ticket → reload → enabled 集不含它 → 中间件滤掉 → /internal/tools 也反映。
"""

import httpx

from app.mcp.client import PLATFORM_BASE_URL

# 默认全启用：engine 先于 platform 启动、或 reload 尚未到达时，不至于把工具全滤没（可用性优先）。
# 真正的权威以 platform /api/registry/exposed 为准，startup 与每次 reload 都会拉取覆盖。
# E4：默认集扩到业务取数七工具 + 工单三件套（与 V6/V3 注册种子一致）。
_enabled_mcp: set[str] = {
    "query_value", "query_trend", "query_rank", "query_share",
    "query_compare", "query_default", "query_turnover",
    "create_ticket", "get_ticket", "list_tickets",
}


async def refresh_enabled() -> set[str]:
    """从 platform /api/registry/exposed 拉当前 MCP 暴露面，覆盖缓存。

    入参：无。出参：刷新后的启用集合。
    容错：platform 不可达时保留旧缓存（不抛断 agent），仅记录——启停是低频管理动作，短暂不一致可接受。
    """
    global _enabled_mcp
    try:
        async with httpx.AsyncClient(timeout=10) as http:
            # 机器门（2026-12-17 全量上锁）：exposed 验契约② X-Contract-Version=1，不带 400
            resp = await http.get(f"{PLATFORM_BASE_URL}/api/registry/exposed",
                                  headers={"X-Contract-Version": "1"})
            resp.raise_for_status()
            _enabled_mcp = set(resp.json())
    except Exception as exc:  # noqa: BLE001 — 刷新失败不该中断服务，保留旧值
        print(f"[registry] refresh_enabled 失败，保留旧缓存: {exc}")
    return _enabled_mcp


def enabled_mcp_tools() -> set[str]:
    """读当前启用集合（纯内存，供中间件每次模型调用前过滤用）。"""
    return _enabled_mcp