"""同步子代理定义（阶段 5 / G5，用户裁决②：取数分析员 + 制度研究员）。

职责：两个**独立的小 agent**，各自工具白名单 + 独立行为指令 + 调用次数上限，
  由主代理经 task 工具派发（进程内 ainvoke，不走 HTTP）。
为什么切这两个：产品 J1（周转归因）要"多仓多 SKU 批量取数"，J2（制度问答）要"多篇制度比较"；
  这两类活都是"批量、可并行、结果是一份报告"，适合子代理；单个数值/单篇制度主代理自办更快。
教材参照：教材仓库 app/agents/subagents/sync_subagents.py:64-90（web-fetch：ModelCallLimit(10)、
  报告 summary≤5000 字符）与 :131-169（document-research：仅 document_search、ModelCallLimit(20)、
  证据带 document_id/chunk_index/excerpt）。我们照其"工具白名单 + 调用上限 + 结构化报告"设计，
  但用纯 langchain create_agent 自研（用户裁决①，不引 deepagents）。

关键纪律：子代理**看不到主对话**（只收到 task 的 description），所以报告必须自带来源与口径；
  主代理拿到报告后要核验再交付（教材 prompt.py:18 同款）。
"""
from __future__ import annotations

import os

from langchain.agents import create_agent
from langchain.agents.middleware import (
    ModelCallLimitMiddleware,
    ToolCallLimitMiddleware,
    ToolErrorMiddleware,
    ToolRetryMiddleware,
)

from app import tools as t
from app.middleware.billing import make_billing_middleware
from app.middleware.model_resilience import build_chain, make_model_resilience
from app.middleware.tool_filter import make_registry_filter

_QUERY_TOOLS = [
    t.query_value, t.query_trend, t.query_rank, t.query_share,
    t.query_compare, t.query_default, t.query_turnover,
]
_QUERY_NAMES = [
    "query_value", "query_trend", "query_rank", "query_share",
    "query_compare", "query_default", "query_turnover",
]


def _tool_error(exc, request):
    """子代理的工具异常同样转成模型可见消息（不崩整个派发）。"""
    name = request.tool_call.get("name", "?")
    return f"工具 {name} 执行失败（{type(exc).__name__}）：{exc}。请如实说明失败，不要编造结果。"


def _build(name: str, tools: list, tool_names: list[str], prompt: str,
           model_call_limit: int = 10, tool_limits: dict[str, int] | None = None):
    """建一个子代理：模型链 + registry 过滤 + 只读重试 + 错误转消息 + 调用上限。

    入参：name 标识（观测用）/ tools 工具对象 / tool_names 名字（过滤与重试用）/ prompt 行为指令 /
      model_call_limit 单次派发最多几轮模型调用 / tool_limits 每工具上限。
    为什么要有上限：子代理是"放大器"，一次派发=一整个 agent run；不限会让一个请求炸出几十次模型调用
      （教材 ModelCallLimit(10)/(20) 同款理由）。超限 exit_behavior="end" 优雅结束并交回已有结果。
    """
    chain = build_chain(
        os.environ.get("MODEL_NAME", "qwen-plus"),
        os.environ.get("MODEL_FALLBACK", "qwen-flash"),
    )
    middleware = [
        make_billing_middleware(),  # 阶段7 计费：子代理花的钱也记到父 thread_id 头上（configurable 透传）
        make_model_resilience(chain, f"subagent:{name}"),
        make_registry_filter(tool_names),
        ToolRetryMiddleware(max_retries=1, tools=tool_names),   # 子代理工具全只读，可安全重试
        ToolErrorMiddleware(on_error=_tool_error),
        ModelCallLimitMiddleware(run_limit=model_call_limit, exit_behavior="end"),
    ]
    for tool_name, limit in (tool_limits or {}).items():
        middleware.append(ToolCallLimitMiddleware(tool_name=tool_name, run_limit=limit, exit_behavior="end"))
    return create_agent(model=chain[0], tools=tools, middleware=middleware, system_prompt=prompt)


# ① 取数分析员：只给七取数工具（无检索、无写），专做批量数值与对比
DATA_ANALYST = _build(
    "data-analyst", _QUERY_TOOLS, _QUERY_NAMES,
    prompt=(
        "你是取数分析员，只负责用取数工具拿数值并做对比分析。参考日 2026-12-05，区间 2026-11-06 至 2026-12-05。"
        "仓库：华东仓=WH-EAST、华南仓=WH-SOUTH、华北仓=WH-NORTH（工具接受中文名与口语写法，原样传即可）。"
        "\n\n【报告格式（必须遵守）】"
        "\n- 结论：一句话给出关键数值/排序/差值。"
        "\n- 证据表：每行「指标 | 仓 | SKU | 数值 | 工具名(参数) | 参考日」。"
        "\n- 异常与缺口：无数据/无定义的项如实列出，绝不编造数值。"
        "\n- 报告控制在 5000 字符内；不要复述任务描述，不要输出与数值无关的内容。"
        "\n\n【纪律】数值必须来自工具返回；缺必要参数时在报告里标注'缺参待确认'，不要猜测。"
    ),
    model_call_limit=10,
)

# ② 制度研究员：只给 search_docs（无取数、无写），专做多篇制度检索与比较
POLICY_RESEARCHER = _build(
    "policy-researcher", [t.search_docs], ["search_docs"],
    prompt=(
        "你是制度研究员，只负责检索制度文档并做比较分析。"
        "\n\n【报告格式（必须遵守）】"
        "\n- 结论：一句话回答任务问题。"
        "\n- 证据：每条结论后附 [DOC-xxx] 编号与原文摘录（摘录≤200字）。"
        "\n- 冲突：多篇制度口径不一致时并列呈现，说明差异，不擅自取其一。"
        "\n- 缺口：检索结果为空时明确写'检索结果为空/无相关文档'，不得编造条文。"
        "\n- 报告控制在 5000 字符内。"
        "\n\n【纪律】身份由系统注入，不得自行假设或切换用户；只引用当前身份有权访问的文档。"
    ),
    model_call_limit=10,
    tool_limits={"search_docs": 12},   # 检索可多次（换关键词/多篇比较），但设上限防打转
)

# 名字 → 子代理（task 工具的白名单；名字写错要早失败并列出合法名）
SUBAGENTS = {
    "data-analyst": DATA_ANALYST,
    "policy-researcher": POLICY_RESEARCHER,
}

DESCRIPTIONS = {
    "data-analyst": "批量取数与多仓/多SKU数值对比分析（只读七取数工具），产出带证据表的数值报告",
    "policy-researcher": "多篇制度检索与口径比较（只读 search_docs），产出带 [DOC-xxx] 引用的制度报告",
}
