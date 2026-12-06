"""异步深研任务工具（阶段 5 / G5，用户裁决②的"1 异步"）。

职责：start_async_research 启动后台研究 run 并**立即返回 task_id**；check_async_task 按 task_id 查状态/取报告。
为什么异步：深研（多仓对比+多篇制度+报告写作）耗时长，前台同步等会把用户卡住；
  后台独立 thread 跑，前台继续答别的题（G5 断言1"异步跑着前台不卡"）。
机制（照教材 async_subagents.py:138-152，但用显式 URL 而非平台内部 ASGI）：
  langgraph_sdk.get_client(url=ENGINE_SELF_URL) → threads.create(metadata 标记 async_subagent)
  → runs.create(assistant_id="deep_research") → task_id = 后台 thread_id。
  为什么显式 URL：公开 dev 服务器的内部 ASGI 传输不保证可用，走本机 HTTP 确定可行（自研取舍，已记设计文档）。
回传=**拉模式**（沿用教材默认）：start 后报告 task_id 即停，用户问进度才 check；
  不做后台自动轮询/推送——那需要常驻 worker 与推送通道，超出 MVP 且教材也是拉模式。
台账写 state.async_tasks（随 checkpoint 持久化、活过上下文压缩），check 用 runs.list 取最新 run，
  因此即使台账被压缩掉、只要用户给出 task_id 仍能查（双保险）。
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Annotated

from langchain_core.messages import ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import InjectedToolCallId, tool
from langgraph.types import Command
from langgraph_sdk import get_client

# 本机 engine 自调用地址：异步 run 由同一个 dev 服务器承载（四 graph 同进程）
SELF_URL = os.environ.get("ENGINE_SELF_URL", "http://127.0.0.1:2024")
# 终态集合（教材同款）：到了这些状态就不必再 live 查询 run，直接读结果/错误
TERMINAL = {"cancelled", "success", "error", "timeout", "interrupted"}
_REPORT_CAP = 6000   # 报告回传硬上限，防撑爆主上下文（与 task 工具一致）


def _client():
    """每次取客户端（SDK 内部持 httpx 连接池；显式 URL 避免依赖平台内部传输）。"""
    return get_client(url=SELF_URL)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@tool
async def start_async_research(
    description: str,
    config: RunnableConfig,
    tool_call_id: Annotated[str, InjectedToolCallId],
) -> Command:
    """启动一项后台深度研究任务，立即返回 task_id（不等待结果）。

    适用于耗时研究：多仓滞销归因、供应商专题、制度与数据交叉核验并产出报告。
    description 必须自包含（后台研究员看不到本对话）：写清研究对象、仓库/SKU/日期范围、要回答的问题、报告要求。
    调用后**必须**把 task_id 告诉用户并结束本轮回答，不要立刻调 check_async_task；
    用户之后问进度时再用 check_async_task(task_id) 查询。
    """
    if not description or not description.strip():
        return Command(update={"messages": [ToolMessage(
            content="description 为空：后台研究员看不到本对话，请写清研究对象/范围/要回答的问题。",
            tool_call_id=tool_call_id)]})
    configurable = dict(config.get("configurable") or {})
    client = _client()
    try:
        # 后台 thread 打 metadata：便于区分"异步子代理线程"与用户会话线程（教材同款标记）
        thread = await client.threads.create(metadata={
            "thread_type": "async_subagent",
            "parent_thread_id": configurable.get("thread_id"),
            "owner": configurable.get("user_id"),
            "preset": configurable.get("preset"),
        })
        task_id = thread["thread_id"]
        run = await client.runs.create(
            task_id,
            assistant_id="deep_research",
            input={"messages": [{"role": "user", "content": description}]},
            # 身份透传：后台研究员的 search_docs 也要按 owner 隔离，不能拿错身份
            config={"configurable": {
                "user_id": configurable.get("user_id", "u_ops_alice"),
                "preset": "deep_research",
            }},
            multitask_strategy="reject",   # 同一后台线程已有 run 在跑时拒绝，避免并发互踩
        )
    except Exception as exc:  # noqa: BLE001 — 启动失败要让主代理如实告知，而不是崩 run
        return Command(update={"messages": [ToolMessage(
            content=f"启动后台研究失败（{type(exc).__name__}）：{exc}。请如实告知用户，或改为同步派发子代理。",
            tool_call_id=tool_call_id)]})

    entry = {
        "task_id": task_id,
        "run_id": run.get("run_id"),
        "description": description[:200],
        "status": run.get("status", "pending"),
        "started_at": _now(),
    }
    text = (f"后台研究已启动：task_id={task_id}（run_id={entry['run_id']}，状态={entry['status']}）。"
            "请把 task_id 告诉用户并结束本轮回答；用户问进度时再用 check_async_task 查询。")
    # 台账写 state（活过压缩）+ 回一条 ToolMessage 给模型
    return Command(update={"async_tasks": {task_id: entry},
                           "messages": [ToolMessage(content=text, tool_call_id=tool_call_id)]})


@tool
async def check_async_task(task_id: str, config: RunnableConfig) -> str:
    """查询后台研究任务的状态；已完成则取回报告全文。

    task_id 来自 start_async_research 的返回（或用户提供的历史任务号）。
    状态含义：pending/running=还在跑（告诉用户稍后再问）；success=已完成（下面附报告）；
    error/timeout/cancelled/interrupted=已终止（如实说明原因，不要编造报告）。
    """
    if not task_id or not task_id.strip():
        return "task_id 为空：请提供 start_async_research 返回的任务号。"
    client = _client()
    try:
        runs = await client.runs.list(task_id, limit=1)   # 取最新 run（update/replan 会产生新 run）
        if not runs:
            return f"task_id={task_id} 没有任何 run 记录：请核对任务号是否正确。"
        run = runs[0]
        status = run.get("status", "unknown")
        if status not in TERMINAL:
            return f"任务 {task_id} 仍在进行（状态={status}）。请告知用户稍后再问进度，不要重复启动同一研究。"
        if status != "success":
            err = run.get("error") or "（无错误详情）"
            return f"任务 {task_id} 已终止，状态={status}，原因：{err}。请如实告知用户，不要编造报告。"
        thread = await client.threads.get(task_id)
        messages = (thread.get("values") or {}).get("messages") or []
        report = ""
        for msg in reversed(messages):
            if msg.get("type") == "ai" and msg.get("content"):
                content = msg["content"]
                report = content if isinstance(content, str) else str(content)
                if report.strip():
                    break
        if not report.strip():
            return f"任务 {task_id} 状态 success 但没有报告内容（可能后台未产出最终答复）。"
        if len(report) > _REPORT_CAP:
            report = report[:_REPORT_CAP] + "\n…[报告超长已截断]"
        return f"任务 {task_id} 已完成（success）。报告如下：\n{report}"
    except Exception as exc:  # noqa: BLE001
        return f"查询任务 {task_id} 失败（{type(exc).__name__}）：{exc}。请如实告知用户查询失败。"


async def update_run(task_id: str, instruction: str, configurable: dict) -> dict:
    """在同一后台线程上追加新 run（replan 用，步骤7 经 L2 审批后调用）。

    multitask_strategy="interrupt"：打断正在跑的旧 run 再按新指令跑（教材 update 同款语义）。
    为什么不在这里暴露成工具：改研究计划属 L2（replan），必须先拿审批通行证，见 replan 工具。
    """
    client = _client()
    run = await client.runs.create(
        task_id,
        assistant_id="deep_research",
        input={"messages": [{"role": "user", "content": instruction}]},
        config={"configurable": {
            "user_id": configurable.get("user_id", "u_ops_alice"),
            "preset": "deep_research",
        }},
        multitask_strategy="interrupt",
    )
    return {"task_id": task_id, "run_id": run.get("run_id"), "status": run.get("status"), "updated_at": _now()}


__all__ = ["start_async_research", "check_async_task", "update_run", "TERMINAL"]
