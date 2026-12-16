"""engine → platform 的 MCP 客户端 + 审批取令牌（阶段 3 / G3）。

职责：
  1. 持有一个模块级 MultiServerMCPClient，连 platform 的 streamable HTTP MCP 端点 /mcp。
  2. call_mcp_tool：开一个 MCP session 调指定工具，把返回的文本内容（JSON 串）交给调用方。
  3. fetch_approval_token：后端通道取审批通行证（GET platform /api/decisions/{id}/token）。
     为什么走后端而不是让模型拿 token：token 是 L2 写操作的"盖章"，一旦进模型上下文就可能被
     复述/泄漏/重放；由 engine 后端取、直接塞进 MCP 调用参数，模型全程只见 decision_id。
为什么每次调用新建 session：langchain-mcp-adapters 0.3.2 的设计就是 per-call session（无长连接），
  简单、无状态、适配 registry 动态增删工具；代价是每次握手开销，工单这种低频写操作可接受。
教材仓库 参照：app/agents/mcp/documentation.py:10-17（tool_name_prefix/handle_tool_errors/gather 容错）。
"""

import os

import httpx
from langchain_mcp_adapters.client import MultiServerMCPClient

# platform 地址全走环境变量：与 application.yml 的 engine.base-url 对称，换端口/换主机不改代码。
PLATFORM_BASE_URL = os.environ.get("PLATFORM_BASE_URL", "http://127.0.0.1:8080")
PLATFORM_MCP_URL = os.environ.get("PLATFORM_MCP_URL", PLATFORM_BASE_URL + "/mcp")

# 模块级单例：构造时不发起连接（懒连接），第一次 session() 才真正握手。
# tool_name_prefix=False：工具名保持 create_ticket 原样（不加服务器前缀），与 registry/台账里的名字一致。
# handle_tool_errors=True：MCP 工具内部抛错时转成 isError 结果而非中断 agent 循环（可用性优先）。
client = MultiServerMCPClient(
    {"opsintel": {"url": PLATFORM_MCP_URL, "transport": "streamable_http"}},
    tool_name_prefix=False,
    handle_tool_errors=True,
)


async def call_mcp_tool(name: str, args: dict) -> str:
    """调 platform 的一个 MCP 工具，返回其文本内容（通常是 JSON 字符串）。

    入参：name=工具名（create_ticket/get_ticket/list_tickets），args=工具参数字典。
    出参：拼接后的文本；若工具标记 isError，原样返回错误文本（由上层决定如何向模型解释）。
    为什么返回字符串而不是 dict：工具结果最终要回灌给模型当 ToolMessage，文本是最通用的载体；
      create_ticket 的 JSON（含 decision_id / ticket_no）由模型或脚本解析。
    """
    async with client.session("opsintel") as session:
        result = await session.call_tool(name, args)
        # CallToolResult.content 是内容块列表；只取 text 块（platform 工具都返回 JSON 文本）。
        texts = [c.text for c in result.content if getattr(c, "type", None) == "text"]
        text = "\n".join(texts) if texts else ""
        if getattr(result, "isError", False):
            return text or f"MCP 工具 {name} 调用出错（无文本详情）"
        return text


async def fetch_approval_token(decision_id: str) -> str:
    """后端取审批通行证。GET platform /api/decisions/{decision_id}/token → {"token": "..."}。

    为什么单独一个函数：把"取令牌"这条后端通道与"调 MCP 工具"分开，职责清晰；
      令牌只在 engine 进程内流转（取到→塞进 create_ticket 的 approval_token 参数→核销），不进模型上下文。
    失败语义：平台返回非 200（未批准/已用/过期）时 raise_for_status 抛错，由包装工具捕获后如实告知模型。
    机器门（2026-12-17 全量上锁）：platform 该端点验契约② X-Contract-Version=1，不带 400——机器通道
      靠契约头而不是 JWT（engine 没有用户令牌）。
    """
    async with httpx.AsyncClient(timeout=10) as http:
        resp = await http.get(f"{PLATFORM_BASE_URL}/api/decisions/{decision_id}/token",
                              headers={"X-Contract-Version": "1"})
        resp.raise_for_status()
        return resp.json()["token"]