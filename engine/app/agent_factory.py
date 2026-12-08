"""agent 工厂（阶段 5 / G5）：一个工厂 + preset 配置 → 四个 graph 入口。

职责：按 preset 声明组装 agent（工具面 / 模型链 / 行为指令 / 中间件栈），
  并导出 langgraph.json 注册的四个 graph：opsintel（运营分析）、research（深研）、
  audit（只读审计）、deep_research（异步后台研究）。
为什么用工厂而非四份复制代码：切换是**配置级**（AGENTS.md 红线：不收用户上传代码、不做引擎插拔层），
  四个 graph 共享同一套容错/过滤/重试机制，差异全在 presets.py 的表里——改配置即改 agent。
教材参照：教材仓库 用 deepagents 的 SubAgentMiddleware/PlanningMiddleware 组装主代理；
  我们纯 langchain 1.5.2 自研（用户裁决①），机制照教材设计、代码自己写，每层可解释。

中间件栈顺序（外→内）：
  model_resilience（按 preset 建链 + 故障注入 + 会话级 override）
  → filter_disabled_tools（registry 停用即消失，G3 断言3）
  → ToolRetryMiddleware（只读幂等工具才重试；mutating 不重试）
  → ToolErrorMiddleware（工具异常转模型可见消息，不崩 run）
  阶段5 后续步骤再插入：记忆注入 / skills 披露 / 摘要 / 旧结果清理 / 大结果 offload。
"""
from __future__ import annotations

from langchain.agents import create_agent
from langchain.agents.middleware import (
    ToolCallLimitMiddleware,
    ToolErrorMiddleware,
    ToolRetryMiddleware,
)

from app.middleware.model_resilience import build_chain, make_model_resilience
from app.middleware.tool_filter import make_registry_filter
from app.presets import get_preset, preset_names
from app.prompts import prompt_for
from app.state import WorkbenchState

# 只读幂等工具可安全重试（瞬时 MCP/连接故障）；create_ticket 是 mutating，不重试
# （重试可能重复建单，且审批 token 一次性）——照教材仓库retry_and_error.py 的原则。
_READONLY = {
    "search_docs", "query_value", "query_trend", "query_rank", "query_share",
    "query_compare", "query_default", "query_turnover", "get_ticket", "list_tickets",
}


def _tool_catalog() -> dict:
    """名字 → 工具对象 的目录。延迟导入避免循环依赖，并让后续步骤新增工具自动可用。

    为什么按名字解析：preset 表里写的是工具名（配置级），工厂负责把名字绑到真实工具对象；
    新增一类工具只需在这里登记，preset 表加名字即可，无需改工厂逻辑。
    """
    from app import tools as t
    catalog = {
        name: getattr(t, name)
        for name in (
            "search_docs", "query_value", "query_trend", "query_rank", "query_share",
            "query_compare", "query_default", "query_turnover",
            "create_ticket", "get_ticket", "list_tickets",
        )
    }
    # 阶段5 步骤3：同步子代理派发工具（本地工具，不归 registry 管）
    from app.subagents.task_tool import task
    catalog["task"] = task
    # 阶段5 步骤4：异步深研启动/查询工具（本地工具；后台 run 由 deep_research graph 承载）
    from app.subagents.async_tasks import check_async_task, start_async_research
    catalog["start_async_research"] = start_async_research
    catalog["check_async_task"] = check_async_task
    # 阶段5 步骤5：常驻规则记忆（本地工具，写 engine PG agent_rules；L1 通知级，不走 registry/审批）
    from app.memory.rules import list_rules, save_rule
    catalog["save_rule"] = save_rule
    catalog["list_rules"] = list_rules
    # 阶段5 步骤6：大结果转存后的分段读取工具（offload 的"按需取回"另一半）
    from app.middleware.context_budget import read_large_result
    catalog["read_large_result"] = read_large_result
    # 阶段5 步骤7：skills 渐进披露的按需读取 + replan（L2，经平台审批闸门）
    from app.middleware.skills import read_skill
    from app.subagents.replan import replan
    catalog["read_skill"] = read_skill
    catalog["replan"] = replan
    # 阶段6：交付物（沙箱生成+上传 / L2 发布）。build_report 是草稿动作，publish_artifact 是不可逆对外动作
    from app.deliverables.tools import build_report, publish_artifact
    catalog["build_report"] = build_report
    catalog["publish_artifact"] = publish_artifact
    return catalog


def _tool_error_message(exc, request):
    """ToolErrorMiddleware 的 on_error：工具异常 → 模型可见的 ToolMessage 文本（而非抛栈崩溃）。

    为什么需要：工具偶发异常（MCP 连接断等）时给模型一条可读失败说明，让它如实告知用户/降级，
    而不是整个 run 崩掉。返回 str → 框架包成 ToolMessage 回灌模型。
    """
    name = request.tool_call.get("name", "?")
    return (f"工具 {name} 执行失败（{type(exc).__name__}）：{exc}。"
            "请据此如实告知用户系统繁忙或改用其他方式，不要编造结果。")


def build_agent(preset_name: str):
    """按 preset 建一个 agent（CompiledStateGraph）。入参 preset 名；出参可注册到 langgraph.json 的 graph。

    模型：链首作为 create_agent 的 model（中间件会在故障/override 时换掉它）。
    工具：preset 声明的名字经目录解析；未登记的名字直接报错（配置写错要早失败，不静默丢工具）。
    """
    cfg = get_preset(preset_name)
    catalog = _tool_catalog()
    missing = [n for n in cfg["tools"] if n not in catalog]
    if missing:
        raise KeyError(f"preset {preset_name} 声明了未登记的工具: {missing}")
    tools = [catalog[n] for n in cfg["tools"]]

    chain = build_chain(cfg["model_primary"], cfg["model_fallback"])
    retryable = [n for n in cfg["tools"] if n in _READONLY]

    middleware = [
        make_model_resilience(chain, preset_name),
        make_registry_filter(cfg["tools"]),
        ToolRetryMiddleware(max_retries=1, tools=retryable),
        ToolErrorMiddleware(on_error=_tool_error_message),
    ]
    # 记忆注入（步骤5）：preset 声明了 memory 命名空间才挂；后台 deep_research memory=None 不写不读用户记忆
    if cfg.get("memory"):
        from app.memory.rules import make_memory_middleware
        middleware.append(make_memory_middleware(preset_name))
    # skills 渐进披露（步骤7）：只注入目录，正文由 read_skill 按需读（与记忆同为 dynamic_prompt，串接生效）
    if cfg.get("skills"):
        from app.middleware.skills import make_skills_middleware
        middleware.append(make_skills_middleware(preset_name))
    # 上下文工程（步骤6）：offload（自研）→ 旧结果清理（原生，不花模型钱）→ 自动摘要（原生，轻量档）
    # 顺序理由：先做"不花钱"的清理，仍超预算才动摘要模型；offload 是工具侧钩子，与模型侧顺序无关。
    budget = cfg.get("budget") or {}
    if budget:
        from app.middleware.context_budget import (
            make_clearing_middleware,
            make_offload_middleware,
            make_summarization_middleware,
        )
        middleware.append(make_offload_middleware(budget["offload_chars"]))
        middleware.append(make_clearing_middleware(budget))
        middleware.append(make_summarization_middleware(budget))
    # 派发纪律（教材 tool_limits.py:8-18）：主代理对 task 限 run_limit=10，超限优雅结束而非无限派发。
    # 为什么限：子代理派发是"放大器"，一次派发=一整个子 agent run；不限会让一个请求炸出几十次模型调用。
    if "task" in cfg["tools"]:
        middleware.append(ToolCallLimitMiddleware(tool_name="task", run_limit=10, exit_behavior="end"))

    return create_agent(
        model=chain[0],
        tools=tools,
        middleware=middleware,
        system_prompt=prompt_for(preset_name),
        # 会话 state 扩展：异步任务台账 + 大结果转存区（随 checkpoint 持久化、活过上下文压缩）
        state_schema=WorkbenchState,
    )


# ---- 四个 graph 入口（langgraph.json 指向这里）----
# 前台三 preset：会话级切换 = platform 换 assistant_id；后台 deep_research：由异步任务工具启动。
opsintel = build_agent("opsintel")
research = build_agent("research")
audit = build_agent("audit")
deep_research = build_agent("deep_research")

__all__ = ["build_agent", "opsintel", "research", "audit", "deep_research", "preset_names"]
