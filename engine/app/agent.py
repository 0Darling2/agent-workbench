"""主 graph（阶段 1 起，阶段 3 / G3 加工具面动态过滤）。

职责：一个带工具的 ReAct agent，作为 langgraph.json 注册的 opsintel graph。
为什么用 langchain.agents.create_agent：langchain 1.x 的标准 agent 工厂，
  自带"模型↔工具"循环与消息状态；教材仓库 用 deepagents 在其上加规划/文件系统/子代理，
  我们阶段 5 再演进到那一步，当前保持最小可解释。
checkpoint 不在这里配：langgraph-api 明确拒绝 graph 自带 checkpointer（ValueError）。
  形态裁决（m00876）：公开 dev 固定 inmem runtime，快照落 engine/.langgraph_api/*.pckl（重启可恢复，
  G1 断言 3 验它）；PG 落库属部署形态（POSTGRES_URI 仅部署生效，阶段 7 再验）。
工具面：本地 search_docs（RAG）/lookup_inventory（桩）+ MCP 工单三件套（create/get/list_ticket）。
阶段 3 新增 wrap_model_call 中间件：每次调模型前按 registry 启用集过滤 MCP 工具——
  registry 停用某工具 → platform 推送 reload → 中间件下一次就把它从模型可见工具面里摘掉（G3 断言3）。
"""

import os

from langchain.agents import create_agent
from langchain.agents.middleware import wrap_model_call
from langchain_openai import ChatOpenAI

from app.mcp.registry import enabled_mcp_tools
from app.tools import (
    create_ticket,
    get_ticket,
    list_tickets,
    lookup_inventory,
    search_docs,
)

# 模型配置全走环境变量：换供应商/换模型只改 .env，不改代码（阶段 5 的模型 override 也复用这条路径）
_model = ChatOpenAI(
    base_url=os.environ["OPENAI_BASE_URL"],
    api_key=os.environ["OPENAI_API_KEY"],
    model=os.environ.get("MODEL_NAME", "deepseek-chat"),
    temperature=0,  # 调研/数值场景要可复现，评测集才有意义
)

# 本地工具永远在工具面里（不归 registry 管）；MCP 工具受启停控制。
_LOCAL_TOOLS = {"search_docs", "lookup_inventory"}


@wrap_model_call
async def filter_disabled_tools(request, handler):
    """每次模型调用前，把 registry 已停用的 MCP 工具从 request.tools 里滤掉。

    为什么在 wrap_model_call 而不是改 graph 静态工具表：工具启停是运行时事件，
      静态表无法反映；中间件逐次过滤让"停用即消失"无需重建 graph。
    handler(request.override(tools=...)) 用过滤后的工具面执行本次模型调用。
    """
    enabled = enabled_mcp_tools()
    visible = [t for t in request.tools
               if t.name in _LOCAL_TOOLS or t.name in enabled]
    return await handler(request.override(tools=visible))


# system prompt 先给最小人设；阶段 5 起由 preset 注入（agent 可切换的三层之一）
agent = create_agent(
    model=_model,
    tools=[lookup_inventory, search_docs, create_ticket, get_ticket, list_tickets],
    middleware=[filter_disabled_tools],
    system_prompt=(
        "你是 OpsIntel 运营分析助手。回答库存/周转数值问题时必须调用 lookup_inventory 工具；"
        "回答制度/政策/口径类问题时必须调用 search_docs 工具并引用检索到的原文；"
        "创建工单用 create_ticket（写操作需审批：首次调用返回待审批单号后，提示用户批准，"
        "批准后带同一 decision_id 与完全相同参数重试）；查工单用 get_ticket/list_tickets。"
        "不得编造数值或条文；工具返回桩数据、空结果或审批要求时如实说明。"
    ),
)
