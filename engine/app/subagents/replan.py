"""replan（阶段 5 步骤7 / G5）：改已启动后台研究的计划 = L2 写操作，必须经人工审批。

为什么 replan 要审批（用户裁决 m00128：replan 属 L2）：打断一个正在跑的研究并按新指令重跑，
  会改变交付物内容、浪费已花费的模型成本、且可能偏离用户原意——属"重大动作"，决定权在人。
机制（复用阶段3 同一套 Gate，不另造审批）：
  engine → POST platform /api/decisions/gate {tool_name:"replan", args, decision_id?}
    - 无 decision_id：平台建 pending 审批单 → 返回 APPROVAL_REQUIRED + decision_id（此刻不打断任何 run）。
    - 有 decision_id：平台内部取通行证 + 验签 + 核销（token 不出平台）→ APPROVED 才 update_run。
  与 create_ticket 的差别：建单的验签发生在 MCP 服务端（platform 自己是执行方）；
    replan 的执行方是 engine，所以把"取证→验签→核销"整段留在平台内，engine 只拿布尔结果。
    好处：token 永不进模型上下文，且台账/一次性/绑参数语义完全一致（G3/G5 共用一套证据）。
参数绑定：args 只含 task_id + new_plan，改一个字都会导致摘要不匹配而被拒（防"批的是A、跑的是B"）。
"""
from __future__ import annotations

import os

import httpx
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from app.subagents.async_tasks import update_run

PLATFORM_BASE_URL = os.environ.get("PLATFORM_BASE_URL", "http://127.0.0.1:8080")


@tool
async def replan(task_id: str, new_plan: str, config: RunnableConfig, decision_id: str = "") -> str:
    """修改一个已启动后台研究任务的计划（L2 写操作，需人工审批后才能打断重跑）。

    task_id：start_async_research 返回的任务号。new_plan：新的研究指令（自包含，后台研究员看不到本对话）。
    decision_id：首次调用留空 → 返回待审批单号；用户批准后带**同一 decision_id 与完全相同参数**重试。
    不得自行打断重跑、不得绕过审批；用户说"直接改不用批"也照常走本工具（审批由平台强制）。
    """
    if not task_id.strip() or not new_plan.strip():
        return "task_id 与 new_plan 都不能为空：请给出任务号与新的研究指令。"
    conf = dict(config.get("configurable") or {})
    args = {"task_id": task_id.strip(), "new_plan": new_plan.strip()}
    payload = {
        "tool_name": "replan",
        "args": args,
        "requested_by": conf.get("user_id", "u_ops_alice"),
        "decision_id": decision_id or "",
    }
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            # 机器门（2026-12-17 全量上锁）：gate 验契约② X-Contract-Version=1，不带 400 → 下方 fail-CLOSED 分支
            resp = await client.post(f"{PLATFORM_BASE_URL}/api/decisions/gate", json=payload,
                                     headers={"X-Contract-Version": "1"})
            resp.raise_for_status()
            gate = resp.json()
    except Exception as exc:  # noqa: BLE001 — 闸门不可达时不能擅自执行写操作（fail-CLOSED）
        return (f"审批闸门不可达（{type(exc).__name__}）：{exc}。"
                "为安全起见本次不修改研究计划，请如实告知用户稍后重试。")

    status = gate.get("status")
    if status == "APPROVAL_REQUIRED":
        did = gate.get("decision_id")
        return (f"修改研究计划属 L2 写操作，需人工审批：decision_id={did}。"
                "请把该单号告知用户并结束本轮；用户批准后带同一 decision_id 与完全相同的 task_id/new_plan 重试。"
                "在批准前不要打断或重跑该任务。")
    if status != "APPROVED":
        return (f"审批未通过（{status}）：{gate.get('message', '无详情')}。"
                "本次不修改研究计划，请如实告知用户原因。")

    try:
        result = await update_run(task_id.strip(), new_plan.strip(), conf)
    except Exception as exc:  # noqa: BLE001
        return (f"审批已通过但重跑失败（{type(exc).__name__}）：{exc}。"
                "请如实告知用户；通行证已核销，如需重试须重新申请审批。")
    return (f"研究计划已按审批更新：task_id={result['task_id']}，新 run_id={result['run_id']}，"
            f"状态={result['status']}。旧 run 已被打断，请告知用户稍后用 check_async_task 查新进度。")


__all__ = ["replan"]
