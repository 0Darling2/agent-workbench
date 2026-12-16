"""preset 注册中心（阶段 5 / G5，用户裁决④：运营分析 / 深研 / 只读审计）。

职责：把"一个 agent 长什么样"变成**配置**而非代码——工具面、模型档位、skills 包、记忆命名空间、
  上下文预算、是否允许派发子代理/启动异步任务，全部在这里按 preset 声明。
为什么这么设计：用户要求"agent 不是固定的、要可切换"（m00124），且切换必须是**配置级**
  （不收用户上传代码、不做引擎插拔层，AGENTS.md 红线）。教材仓库 没有 preset 切换机制
  （研读简报确认"未找到"），这是我们的自研差异点：三个 graph 入口共享一个工厂，差异全在本表。

切换怎么生效：platform 的 ChatRequest.preset → EngineClient 的 assistant_id → langgraph.json 里
  对应的 graph 入口 → 本表 → 工厂建出的 agent。同一 thread 可换 preset（会话级切换），
  记忆按 (user_id, preset) 命名空间天然不串（G5 断言3）。

入参出参：PRESETS 是 dict[str, dict]；get_preset(name) 返回配置（未知名字回落 opsintel，
  避免平台传错 preset 时整个 run 崩掉——但会在 /internal/presets 里暴露合法集合供校验）。
"""
from __future__ import annotations

import os

# 只读取数七工具（E4 建，MCP 暴露，受 registry 启停控制）——三个 preset 都有，是业务问答的地基
_QUERY_TOOLS = [
    "query_value", "query_trend", "query_rank", "query_share",
    "query_compare", "query_default", "query_turnover",
]

# 工单三件套（阶段3）：create_ticket 是 L2 写操作（需审批通行证），get/list 是只读
_TICKET_READ = ["get_ticket", "list_tickets"]
_TICKET_WRITE = ["create_ticket"]

# 异步深研两件套（阶段5 步骤4）：start 启动后台 run 立即返回 task_id，check 拉模式查状态/取报告
_ASYNC_TOOLS = ["start_async_research", "check_async_task"]

# 交付物两件套（阶段6）：build_report 沙箱生成+上传（草稿，不可下载）；
# publish_artifact 是 L2 不可逆对外发布，必须人工批准。拆两个工具=逼模型显式走一次审批。
_DELIVERABLE_TOOLS = ["build_report", "publish_artifact"]

# 上下文预算（docs/design/阶段5设计.md §3.5：照教材按我们模型上下文缩小，便于演示触发）
# offload_chars：工具结果超过这么多字符就转存 state + 预览（教材 20000 tokens≈80000 字符，我们 8000）
# clear_trigger/clear_at_least/keep：旧工具结果清理（原生 ContextEditingMiddleware）
# sum_tokens/sum_messages/sum_keep：自动摘要触发与保留（原生 SummarizationMiddleware）
_BUDGET_MAIN = {
    # 三个阈值都可用环境变量调（默认=设计文档值）：G5 演示档把 offload/摘要阈值调小，
    # 让"触发"在几十条消息内可见——阈值是配置旋钮，不是硬编码（验收脚本 run-g5.ps1 会显式设演示档）。
    "offload_chars": int(os.environ.get("OFFLOAD_CHARS", "8000")),
    "clear_trigger": 20000, "clear_at_least": 3000, "clear_keep": 4,
    "sum_tokens": int(os.environ.get("SUM_TOKENS", "60000")),
    "sum_messages": int(os.environ.get("SUM_MESSAGES", "40")),
    "sum_keep": 8,
}
# 异步后台研究 graph：预算更紧（教材异步版 90000 tokens|50 msgs，我们 30000|30），
# 因为后台任务无人盯着，上下文膨胀要更早压下去，避免长研究把窗口吃满。
_BUDGET_ASYNC = {
    "offload_chars": 8000,
    "clear_trigger": 12000, "clear_at_least": 2000, "clear_keep": 3,
    "sum_tokens": 30000, "sum_messages": 30, "sum_keep": 6,
}

PRESETS: dict[str, dict] = {
    # ① 运营分析（默认）：日常业务问答 + 经审批建工单 + 可派子代理/启动异步深研
    "opsintel": {
        "label": "运营分析",
        "description": "库存/周转/制度问答，可经审批创建工单，可派发子代理与启动异步深研",
        "tools": ["search_docs", *_QUERY_TOOLS, *_TICKET_READ, *_TICKET_WRITE, "task", *_ASYNC_TOOLS,
                  "save_rule", "list_rules", "read_large_result", "read_skill", "replan",
                  *_DELIVERABLE_TOOLS],
        "model_primary": os.environ.get("MODEL_NAME", "qwen-plus"),
        "model_fallback": os.environ.get("MODEL_FALLBACK", "qwen-flash"),
        "skills": ["ops-analysis"],
        "memory": "opsintel",          # 记忆域末段：agent_rules 主键 (user_id, preset) 的 preset 段
        "allow_task": True,            # 允许派发同步子代理（m07906 起由 agent_factory 强制过滤，不再只是声明）
        "allow_async": True,           # 允许启动异步深研（同上：工厂按此剥工具，杜绝双事实来源漂移）
        "budget": _BUDGET_MAIN,
    },
    # ② 深研：多文档/多仓比较与报告写作，可启动异步任务、replan 走 L2；不直接改业务（无 create_ticket）
    "research": {
        "label": "深研",
        "description": "多仓对比/制度比较/供应商与滞销深研，产出报告；可启动异步任务，replan 需审批",
        "tools": ["search_docs", *_QUERY_TOOLS, *_TICKET_READ, "task", *_ASYNC_TOOLS,
                  "save_rule", "list_rules", "read_large_result", "read_skill", "replan",
                  *_DELIVERABLE_TOOLS],
        "model_primary": os.environ.get("MODEL_NAME", "qwen-plus"),
        "model_fallback": os.environ.get("MODEL_FALLBACK", "qwen-flash"),
        "skills": ["deep-research"],
        "memory": "research",
        "allow_task": True,
        "allow_async": True,
        "budget": _BUDGET_MAIN,
    },
    # ③ 只读审计：无任何写工具、无异步启动、无子代理派发；模型用轻量档省成本（切换差异肉眼可见）
    "audit": {
        "label": "只读审计",
        "description": "只读取数与制度核查，无写操作/无异步任务；轻量模型档，低成本复核",
        "tools": ["search_docs", *_QUERY_TOOLS, "list_rules", "read_large_result", "read_skill"],
        "model_primary": os.environ.get("MODEL_AUDIT", "qwen-flash"),
        "model_fallback": os.environ.get("MODEL_NAME", "qwen-plus"),
        "skills": ["audit-report"],
        "memory": "audit",
        "allow_task": False,
        "allow_async": False,
        "budget": _BUDGET_MAIN,
    },
    # 异步后台研究 graph（不是前台 preset）：只产出报告，不派子代理/不再启动异步（防递归），不写常驻记忆
    "deep_research": {
        "label": "异步深研（后台）",
        "description": "后台研究 graph：取数+检索+写作，产出研究报告；无派发/无异步启动，防递归",
        # 后台只给 build_report（产出草稿），**不给 publish_artifact**：
        # 后台无人盯着，对外发布这种不可逆动作必须回到前台由人批准（阶段6 设计）
        "tools": ["search_docs", *_QUERY_TOOLS, "read_large_result", "read_skill", "build_report"],
        "model_primary": os.environ.get("MODEL_NAME", "qwen-plus"),
        "model_fallback": os.environ.get("MODEL_FALLBACK", "qwen-flash"),
        "skills": ["deep-research"],
        "memory": None,                # 后台任务不写用户常驻记忆（避免污染前台规则）
        "allow_task": False,
        "allow_async": False,
        "budget": _BUDGET_ASYNC,
        "background": True,
    },
}

DEFAULT_PRESET = "opsintel"

# ---- 自定义 YAML preset 合并（阶段 7 / G7，路线 md:94 registry 深化）----
# engine/presets_custom/*.yaml 在 import 时合并进 PRESETS：覆盖模式改已有 preset 配置，
# 新增模式带 base 继承。坏文件跳过并打 WARNING（一份写坏的运营配置不该拖死标准 graph）。
# 必须放在 PRESETS 定义之后（合并目标要先存在）。
from app.custom_presets import apply_custom_presets  # noqa: E402

CUSTOM_LOADED = apply_custom_presets(PRESETS)


def get_preset(name: str | None) -> dict:
    """取 preset 配置；未知/空名字回落默认（平台传错不至于崩 run）。"""
    return PRESETS.get(name or DEFAULT_PRESET, PRESETS[DEFAULT_PRESET])


def preset_names() -> list[str]:
    """前台可切换的 preset 名（不含后台 deep_research）——platform 校验与列表用。"""
    return [k for k, v in PRESETS.items() if not v.get("background")]


def describe_presets() -> list[dict]:
    """/internal/presets 与 platform /api/presets 的权威数据源（单一事实来源在 engine）。"""
    return [
        {
            "name": k,
            "label": v["label"],
            "description": v["description"],
            "tools": v["tools"],
            "modelPrimary": v["model_primary"],
            "modelFallback": v["model_fallback"],
            "skills": v["skills"],
            "memoryNamespace": v["memory"],
            "allowTask": v["allow_task"],
            "allowAsync": v["allow_async"],
            "background": bool(v.get("background")),
            # 预算也对外公开：验收/前端要能看见"当前生效阈值"，而不是猜环境变量（单一事实来源）
            "budget": v.get("budget"),
            # 阶段7：自定义 YAML preset 标记（管理端 preset 卡片可见来源文件）
            "custom": bool(v.get("_custom")),
            "customFile": v.get("_custom_file", ""),
        }
        for k, v in PRESETS.items()
    ]
