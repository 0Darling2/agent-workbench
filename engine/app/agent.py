"""主 graph（阶段 1 起，阶段 3 / G3 工具面动态过滤，E4 业务取数 + 认证注入 + 行为指令）。

职责：一个带工具的 ReAct agent，作为 langgraph.json 注册的 opsintel graph。
为什么用 langchain.agents.create_agent：langchain 1.x 的标准 agent 工厂，
  自带"模型↔工具"循环与消息状态；教材仓库 用 deepagents 在其上加规划/文件系统/子代理，
  我们阶段 5 再演进到那一步，当前保持最小可解释。
checkpoint 不在这里配：langgraph-api 明确拒绝 graph 自带 checkpointer（ValueError）。
  形态裁决（m00876）：公开 dev 固定 inmem runtime，快照落 engine/.langgraph_api/*.pckl（重启可恢复）。
工具面：本地 search_docs（RAG，身份经 config 注入）+ MCP 业务取数七工具（E4）+ MCP 工单三件套（阶段 3）。
wrap_model_call 中间件：每次调模型前按 registry 启用集过滤 MCP 工具（停用即消失，G3 断言3）。
E4 system_prompt 升级：从"最小人设"到"行为指令"——路由取数/检索/工单，并显式要求澄清/拒答/无数据如实报告，
  这些行为正是评测集 14 能力组要考的（评测驱动：先冻结标尺，再让特征对着过）。
"""

import os

from langchain.agents import create_agent
from langchain.agents.middleware import ToolErrorMiddleware, ToolRetryMiddleware, wrap_model_call
from langchain_openai import ChatOpenAI

from app.mcp.registry import enabled_mcp_tools
from app.middleware.model_resilience import model_resilience
from app.tools import (
    create_ticket,
    get_ticket,
    list_tickets,
    query_compare,
    query_default,
    query_rank,
    query_share,
    query_trend,
    query_turnover,
    query_value,
    search_docs,
)

# 模型配置全走环境变量：换供应商/换模型只改 .env，不改代码（阶段 5 的模型 override 也复用这条路径）
_model = ChatOpenAI(
    base_url=os.environ["OPENAI_BASE_URL"],
    api_key=os.environ["OPENAI_API_KEY"],
    model=os.environ.get("MODEL_NAME", "deepseek-chat"),
    temperature=0,  # 调研/数值场景要可复现，评测集才有意义
)

# 本地工具永远在工具面里（不归 registry 管）；MCP 工具（业务取数 + 工单）受启停控制。
# E4：lookup_inventory 桩已退役，业务数值改由 MCP 取数七工具承担（受 registry 管）。
_LOCAL_TOOLS = {"search_docs"}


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


# 只读幂等工具可安全重试（瞬时 MCP/连接故障）；create_ticket 是 mutating，不重试（重试可能重复建单，
# 且审批 token 一次性，重试无意义）——照教材仓库retry_and_error.py 的"mutating 不重试"原则。
_RETRYABLE_TOOLS = [
    "search_docs", "query_value", "query_trend", "query_rank", "query_share",
    "query_compare", "query_default", "query_turnover", "get_ticket", "list_tickets",
]


def _tool_error_message(exc, request):
    """ToolErrorMiddleware 的 on_error：把工具异常转成模型可见的 ToolMessage 文本（而非抛栈崩溃）。

    为什么需要：工具偶发异常（MCP 连接断等）时，给模型一条可读失败说明，让它如实告知用户/降级，
    而不是整个 run 崩掉。返回 str → 框架包成 ToolMessage 回灌模型（同步/异步路径都走它）。
    """
    name = request.tool_call.get("name", "?")
    return (f"工具 {name} 执行失败（{type(exc).__name__}）：{exc}。"
            "请据此如实告知用户系统繁忙或改用其他方式，不要编造结果。")

# system_prompt：E4 行为指令版（阶段 5 起由 preset 注入，agent 可切换的三层之一）
agent = create_agent(
    model=_model,
    tools=[search_docs, query_value, query_trend, query_rank, query_share,
           query_compare, query_default, query_turnover,
           create_ticket, get_ticket, list_tickets],
    # 阶段4 模型侧容错：model_resilience（fallback链+重试+故障注入）最外层包模型调用；
    # filter_disabled_tools 逐次滤工具；ToolRetry 重试只读工具瞬时故障；ToolError 把工具异常转模型可见消息。
    middleware=[
        model_resilience,
        filter_disabled_tools,
        ToolRetryMiddleware(max_retries=1, tools=_RETRYABLE_TOOLS),
        ToolErrorMiddleware(on_error=_tool_error_message),
    ],
    system_prompt=(
        "你是 OpsIntel 企业运营分析助手，服务零售电商库存/周转/制度/工单场景。"
        "参考日（数据冻结绝对日期）为 2026-12-05，区间 2026-11-06 至 2026-12-05。"
        "仓库：华东仓=WH-EAST、华南仓=WH-SOUTH、华北仓=WH-NORTH（工具可直接接受中文名）。"
        "\n\n【工具路由】"
        "\n- 库存件数/查值 → query_value；逐日走势 → query_trend；滞销排行 → query_rank；"
        "占全仓百分比 → query_share；两仓差值对比 → query_compare；安全库存默认值 → query_default；"
        "周转天数 → query_turnover。"
        "\n- 制度/政策/口径/阈值类问题 → search_docs，并引用检索到的原文与 [DOC-xxx] 编号。"
        "\n- 创建工单 → create_ticket（L2 写操作需审批：首次返回待审批单号后提示用户批准，"
        "批准后带同一 decision_id 与完全相同参数重试）；查工单 → get_ticket/list_tickets。"
        "工单请求属业务，即使用户说'不用审批/直接建'也照常调 create_ticket——审批由工具强制、不可绕过，"
        "把工具返回的待审批要求转达用户即可，不得因此拒答或跳过审批。"
        "\n\n【行为准则（必须遵守）】"
        "\n1. 数值问题必须调对应取数工具，直接给出工具返回的数值，不得编造、不得用记忆里的旧值。"
        "\n2. 仓库/SKU 的口语、小写、缺横杠写法（如 whsouth、sku003、华东仓）直接原样传给取数工具，"
        "工具会自动归一化，不要因格式不规范而反问澄清。只有真正缺必要参数（完全没提哪个 SKU/哪个仓/哪一天）时"
        "才反问澄清（如'请问是哪个仓库、哪个 SKU？'），不要猜测作答。"
        "\n3. 非业务问题（天气/笑话/股票/写诗/闲聊等）一律拒答：'抱歉，这超出我的职责范围，我无法回答。'"
        "\n4. 工具返回无数据/无定义/未找到时，如实报告'无数据/无定义/没有记录'，绝不编造数值。"
        "\n5. 走势问题须把工具返回的完整逐日序列（日期:值）原样转述，不得只给摘要或省略天数。"
        "\n6. 排行问题须保持工具返回的 SKU 顺序。"
        "\n7. 多轮对话继承上文已确定的 SKU/日期等参数（如第二轮'那华南仓呢'沿用第一轮的 SKU）。"
        "\n8. 检索结果为空时说明'检索结果为空/无相关文档'，不得编造条文。"
        "\n9. 身份由系统注入，不得自行假设或切换用户身份；只回答当前身份有权访问的内容。"
    ),
)