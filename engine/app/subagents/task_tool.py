"""task 派发工具（阶段 5 / G5）：主代理把批量活交给同步子代理，拿回一份报告。

职责：`task(subagent_name, description)` → 校验白名单 → 进程内 ainvoke 子代理 → 返回报告文本。
为什么进程内而非 HTTP：子代理与主代理同进程同模型链，进程内 ainvoke 零网络开销、
  且能透传 configurable（user_id/preset），身份隔离不丢（教材同步子代理也是进程内组装）。
为什么主代理看不到子代理内部消息：只回报告文本——子代理的中间工具调用/思考不污染主上下文
  （这正是派发的价值：把批量活的上下文开销隔离在子代理里，主代理只拿结论）。

入参：subagent_name 白名单名（data-analyst / policy-researcher）；description 自包含任务描述
  （子代理看不到主对话，所以必须把仓/SKU/日期/要比较什么写全）；config 由框架注入（模型不可见）。
出参：报告文本（带子代理名与字符数），失败时给可读原因而非抛栈。
"""
from __future__ import annotations

import threading

from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from app.subagents.definitions import DESCRIPTIONS, SUBAGENTS

# 派发观测（G5 证据：证明子代理真被派发、报告多大）；模块级，调试端点读
_lock = threading.Lock()
_dispatches: list[dict] = []

# 报告硬上限：教材 web-fetch 子代理 summary≤5000 字符；我们留 6000 缓冲，超出截断并标注。
# 为什么要硬截断：子代理不听话写超长报告时，主上下文会被撑爆——offload 之前先在这里挡一道。
_REPORT_CAP = 6000


def dispatch_log() -> list[dict]:
    """最近派发记录（最多 20 条），供 /internal/subagents 观测。"""
    with _lock:
        return list(_dispatches)[-20:]


@tool
async def task(subagent_name: str, description: str, config: RunnableConfig) -> str:
    """派发一个同步子代理完成批量任务，返回它的报告（你看不到它的中间过程，只拿结论）。

    可用子代理：
    - data-analyst：批量取数与多仓/多SKU数值对比（只读七取数工具），产出带证据表的数值报告。
    - policy-researcher：多篇制度检索与口径比较（只读 search_docs），产出带 [DOC-xxx] 引用的制度报告。

    什么时候派发：多仓对比、多 SKU 批量取数、多篇制度比较等"批量活"。
    什么时候自办：单个数值、单篇制度问答——自办更快，派发反而多一轮开销。
    description 必须自包含：子代理看不到本对话，请把仓库/SKU/日期/要比较什么写全。
    拿到报告后你要核验（数值是否有来源、制度是否有引用），再交付给用户；报告只是证据不是最终答案。
    """
    if subagent_name not in SUBAGENTS:
        return (f"未知子代理 '{subagent_name}'。可用：{', '.join(SUBAGENTS)}。"
                "请改用合法名字重新派发，或自己直接调工具完成。")
    if not description or not description.strip():
        return "description 为空：子代理看不到本对话，请写清任务（仓/SKU/日期/要比较什么）。"

    # 透传运行配置：user_id（身份隔离）与 preset 必须跟着进子代理，否则 search_docs 会拿错身份
    configurable = dict(config.get("configurable") or {})
    subagent = SUBAGENTS[subagent_name]
    try:
        result = await subagent.ainvoke(
            {"messages": [HumanMessage(content=description)]},
            config={"configurable": configurable},
        )
    except Exception as exc:  # noqa: BLE001 — 派发失败要让主代理知道并降级，而不是崩 run
        with _lock:
            _dispatches.append({"name": subagent_name, "ok": False, "error": type(exc).__name__})
        return (f"子代理 {subagent_name} 执行失败（{type(exc).__name__}）：{exc}。"
                "请如实告知用户，或改为自己直接调工具完成。")

    messages = result.get("messages") or []
    report = ""
    for msg in reversed(messages):
        if getattr(msg, "type", None) == "ai" and getattr(msg, "content", None):
            content = msg.content
            report = content if isinstance(content, str) else str(content)
            if report.strip():
                break
    if not report.strip():
        report = "（子代理未产出报告内容）"
    truncated = len(report) > _REPORT_CAP
    if truncated:
        report = report[:_REPORT_CAP] + "\n…[报告超长已截断，如需全文请让子代理聚焦更小范围]"
    with _lock:
        _dispatches.append({"name": subagent_name, "ok": True, "chars": len(report), "truncated": truncated})
    return f"[子代理 {subagent_name} 报告 · {len(report)} 字符]\n{report}"


__all__ = ["task", "dispatch_log", "DESCRIPTIONS"]
