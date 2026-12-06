"""工具面过滤中间件（阶段5 抽出为独立模块，打破循环导入）。

职责：按"受 registry 管的 MCP 工具名集合"建 wrap_model_call 过滤器——
  platform 停用某工具后，engine 每次模型调用前把它从工具面滤掉（G3 断言3"停用即消失"）。
为什么独立成模块：主代理工厂（agent_factory）与子代理（subagents/definitions）都要用它；
  若放在 agent_factory 里，子代理导入它会触发工厂模块级建 graph → 循环导入
  （实测 ImportError: cannot import name 'task' from partially initialized module）。
  抽到 middleware 层后，两边都只依赖这个无副作用的小模块，环断开。
"""
from __future__ import annotations

from langchain.agents.middleware import wrap_model_call

from app.mcp.registry import enabled_mcp_tools

# 受 platform registry 启停控制的 MCP 工具（E4 七取数 + 阶段3 工单三件套）。
# 其余工具（search_docs、task、记忆/skills/offload 等本地工具）永远在工具面里，不归 registry 管。
MCP_MANAGED = {
    "query_value", "query_trend", "query_rank", "query_share",
    "query_compare", "query_default", "query_turnover",
    "create_ticket", "get_ticket", "list_tickets",
}


def make_registry_filter(tool_names: list[str]):
    """按工具名列表建过滤器。入参=该 agent 声明的工具名；出参=wrap_model_call 中间件。

    为什么在 wrap_model_call 而非改静态工具表：工具启停是运行时事件，静态表无法反映；
    逐次过滤让"停用即消失"无需重建 graph。
    """
    local = {n for n in tool_names if n not in MCP_MANAGED}

    @wrap_model_call
    async def filter_disabled_tools(request, handler):
        enabled = enabled_mcp_tools()
        visible = [t for t in request.tools if t.name in local or t.name in enabled]
        return await handler(request.override(tools=visible))

    return filter_disabled_tools
