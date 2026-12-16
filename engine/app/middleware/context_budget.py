"""上下文工程（阶段 5 步骤6 / G5 断言4）：大结果 offload + 旧结果清理 + 自动摘要。

三件事分工（教材同款三层，阈值按我们模型缩小，见 docs/design/阶段5设计.md §3.5）：
  1) offload（自研 wrap_tool_call）：单条工具结果超阈值 → 全文转存 state.large_tool_results，
     消息里只留 head5+tail5 预览 + 取回指引。为什么自研：纯 langchain 没有 deepagents 的
     FilesystemMiddleware/StateBackend，但机制等价——"大结果不进上下文，按需分段读"。
  2) 旧结果清理（原生 ContextEditingMiddleware + ClearToolUsesEdit）：上下文涨到 trigger 就把
     最旧的工具结果替换成占位符，保留最近 keep 条。为什么排除 task：子代理报告是主代理的交付依据，
     清掉会让它无法核验（教材 exclude=("task",) 同款理由）。
  3) 自动摘要（原生 SummarizationMiddleware）：tokens/messages 双阈值触发，把旧消息压成结构化摘要，
     保留最近 keep 条。摘要模型用轻量档 qwen-flash（省成本，摘要不需要强推理）。
为什么 offload 存 state 而非模块级 dict：state 随 checkpoint 持久化，重启可恢复，且**活过摘要/清理**
  （摘要压掉消息后，全文仍在 state 里，read_large_result 照样取得回）——这是教材把大结果放
  StateBackend 的核心理由，我们用 state 字段等价实现。
"""
from __future__ import annotations

import inspect
from typing import Annotated

from langchain.agents.middleware import (
    ClearToolUsesEdit,
    ContextEditingMiddleware,
    SummarizationMiddleware,
    wrap_tool_call,
)
from langchain_core.messages import ToolMessage
from langchain_core.tools import tool
from langgraph.prebuilt import InjectedState
from langgraph.types import Command

from app.middleware.model_resilience import client_for

# 预览规格（照教材）：头 5 行 + 尾 5 行，每行最长 1000 字符，中间用省略标记
_HEAD_LINES = 5
_TAIL_LINES = 5
_LINE_CAP = 1000
# 这些工具的结果不 offload：task 报告是主代理核验依据；异步台账/记忆本身很小
_OFFLOAD_EXCLUDE = {"task", "save_rule", "list_rules", "read_skill", "read_large_result"}


def _preview(text: str) -> str:
    """头尾预览：让模型知道"结果很大、长什么样、怎么取全文"，而不是把全文塞进上下文。"""
    lines = text.splitlines()
    if len(lines) <= _HEAD_LINES + _TAIL_LINES:
        return text[:_LINE_CAP * 2]
    head = [ln[:_LINE_CAP] for ln in lines[:_HEAD_LINES]]
    tail = [ln[:_LINE_CAP] for ln in lines[-_TAIL_LINES:]]
    return "\n".join(head) + f"\n…[中间省略 {len(lines) - _HEAD_LINES - _TAIL_LINES} 行]…\n" + "\n".join(tail)


def make_offload_middleware(threshold_chars: int):
    """按 preset 预算造 offload 中间件：超阈值的工具结果转存 state，只回预览。

    入参 threshold_chars：触发字符数（主 preset 8000，异步 graph 同值；缩小便于演示触发）。
    出参：AgentMiddleware（wrap_tool_call 实现，异步兼容同步/异步工具）。
    """

    @wrap_tool_call
    async def offload(request, handler):
        # handler 可能同步返回或返回 awaitable（工具既有 sync 也有 async）→ 统一处理
        result = handler(request)
        if inspect.isawaitable(result):
            result = await result
        name = (request.tool_call or {}).get("name", "")
        tcid = (request.tool_call or {}).get("id", "")
        if not isinstance(result, ToolMessage) or name in _OFFLOAD_EXCLUDE or not tcid:
            return result
        content = result.content
        text = content if isinstance(content, str) else str(content)
        if len(text) <= threshold_chars:
            return result
        # 全文转存 state（按 tool_call_id 索引），消息只留预览 + 取回指引
        note = (
            f"\n\n[大结果已转存：{len(text)} 字符 > 阈值 {threshold_chars}。"
            f"tool_call_id={tcid}。需要全文时用 read_large_result(tool_call_id='{tcid}', offset=0, limit=50) "
            "分段读取；不要凭预览猜测未读到的内容。]"
        )
        return Command(update={
            "large_tool_results": {tcid: {"tool": name, "text": text, "chars": len(text)}},
            "messages": [ToolMessage(content=_preview(text) + note, tool_call_id=tcid)],
        })

    return offload


@tool
def read_large_result(
    tool_call_id: str,
    state: Annotated[dict, InjectedState],
    offset: int = 0,
    limit: int = 50,
) -> str:
    """分段读取被转存的大工具结果全文（offload 后按需用，等价教材 read_file 的 offset/limit）。

    tool_call_id：预览消息里给出的转存编号。offset：起始行号（0 起）。limit：本次读多少行（默认 50）。
    为什么分段：一次读全文会把刚省下的上下文又吃满；按需读才是 offload 的意义。
    """
    store = (state or {}).get("large_tool_results") or {}
    entry = store.get(tool_call_id)
    if not entry:
        return (f"没有编号 {tool_call_id} 的转存结果（可能已被清理或编号写错）。"
                f"当前可读取的编号：{list(store)[:10]}")
    text = entry.get("text", "")
    lines = text.splitlines()
    offset = max(0, int(offset))
    limit = max(1, min(int(limit), 500))
    chunk = lines[offset:offset + limit]
    if not chunk:
        return f"编号 {tool_call_id} 共 {len(lines)} 行，offset={offset} 已超出范围。"
    more = offset + limit < len(lines)
    tail = (f"\n[还有 {len(lines) - offset - limit} 行未读，继续用 offset={offset + limit}]"
            if more else "\n[已到全文末尾]")
    return (f"编号 {tool_call_id}（工具 {entry.get('tool')}，共 {len(lines)} 行 / {entry.get('chars')} 字符）"
            f"第 {offset + 1}-{offset + len(chunk)} 行：\n" + "\n".join(chunk) + tail)


def make_clearing_middleware(budget: dict):
    """旧工具结果清理（原生）：上下文到 trigger 就清最旧的，保留最近 keep 条，排除 task 报告。"""
    return ContextEditingMiddleware(edits=[ClearToolUsesEdit(
        trigger=budget["clear_trigger"],
        clear_at_least=budget["clear_at_least"],
        keep=budget["clear_keep"],
        exclude_tools=("task",),
        placeholder="[旧工具结果已清理以省上下文；如需原文请重新调用工具或读转存结果]",
    )])


def make_summarization_middleware(budget: dict):
    """自动摘要（原生）：tokens 或 messages 任一超阈值即压缩旧消息，保留最近 keep 条。

    摘要模型用轻量档（qwen-flash）：摘要是"提取要点"任务，不需要主模型的推理档位，省成本。
    """
    return SummarizationMiddleware(
        model=client_for("qwen-flash"),
        trigger=[("tokens", budget["sum_tokens"]), ("messages", budget["sum_messages"])],
        keep=("messages", budget["sum_keep"]),
    )


__all__ = [
    "make_offload_middleware", "read_large_result",
    "make_clearing_middleware", "make_summarization_middleware",
]
