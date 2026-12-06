"""会话 state 扩展（阶段 5）：异步任务台账 + 大结果 offload 存放区。

职责：在 langchain AgentState（messages/jump_to/structured_response）之上加两个字典字段：
  - async_tasks：{task_id: {run_id, description, status, started_at}}，异步研究任务台账。
  - large_tool_results：{tool_call_id: 全文}，超阈值工具结果的转存区（offload）。
为什么放 state 而非模块级 dict：state 随 checkpoint 持久化（dev 落 .langgraph_api/*.pckl），
  重启可恢复、且**能活过上下文压缩**——教材明确把 async_tasks 存 state 的理由就是
  "survive context compaction/offloading"（摘要把旧消息压掉后，台账仍在）。
为什么用 Annotated + 合并 reducer：多个工具/节点并发写同一字段时，默认覆盖会丢数据；
  合并 reducer 让"每次只写自己那一条"的更新安全叠加（dict.update 语义）。
"""
from __future__ import annotations

from typing import Annotated

from langchain.agents import AgentState


def _merge_dict(left: dict | None, right: dict | None) -> dict:
    """字典合并 reducer：右值覆盖同键、保留左值其余键（台账/offload 都是"按 id 追加"语义）。"""
    merged = dict(left or {})
    merged.update(right or {})
    return merged


class WorkbenchState(AgentState):
    """工作台会话状态：消息 + 异步任务台账 + 大结果转存区。"""

    async_tasks: Annotated[dict, _merge_dict]
    large_tool_results: Annotated[dict, _merge_dict]
