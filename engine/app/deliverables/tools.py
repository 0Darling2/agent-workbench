"""交付物工具（阶段 6 / G6）：build_report 生成并上传；publish_artifact 走 L2 发布。

两个工具对应两个决策级别（AGENTS.md 决策纪律）：
  build_report   = L0/L1：只生成草稿并入库，**此时不可下载**，对外没有影响；
  publish_artifact = L2：对外发布不可逆，必须人工批准，无审批单号一律拒绝执行。
为什么拆成两个工具而不是一个"生成并发布"：把不可逆动作单独暴露，
  模型就必须显式走一次审批，无法"顺手"把报告发出去。

参照：教材仓库的产物链路（沙箱生成 → 校验 → OSS 预签名 → 元数据回写）；
  我们用本地子进程沙箱 + 本地目录 + HMAC 签名链接（用户裁决，机制同构载体不同）。
"""
from __future__ import annotations

import json
import os

import httpx
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from app.sandbox import runner
from app.sandbox.spec import SpecError, validate_spec

_PLATFORM = os.environ.get("PLATFORM_BASE_URL", "http://127.0.0.1:8080")
_UPLOAD_TIMEOUT = 60.0     # 上传含两个文件，给宽一点；沙箱本身另有 30s 超时


def _identity(config: RunnableConfig) -> tuple[str, str]:
    """从运行配置取身份与会话。出参 (user_id, thread_id)。
    为什么不由模型传：身份必须系统注入（AGENTS.md 红线），模型自报身份等于允许越权。"""
    conf = (config or {}).get("configurable", {}) or {}
    return conf.get("user_id", "u_ops_alice"), conf.get("thread_id", "")


@tool
def build_report(spec_json: str, config: RunnableConfig) -> str:
    """把报告规格渲染成 Excel + PDF 并上传平台校验入库（草稿，尚不可下载）。

    入参 spec_json：JSON 字符串，字段：
      title(必填)、as_of(参考日)、summary(摘要)、
      sections(数组，每项 heading 必填 / body 可选 / table 可选{columns:[], rows:[[]]})、
      footer(口径说明)、kinds(可选，默认 ["xlsx","pdf"])。
    出参：平台返回的组号与各文件校验结果（含 sha256）。
    注意：本工具**不发布**。要给用户下载链接，必须再调 publish_artifact 并经人工批准。
    """
    user_id, thread_id = _identity(config)
    try:
        raw = json.loads(spec_json)
    except json.JSONDecodeError as exc:
        return f"报告规格不是合法 JSON：{exc}。请重新组织数据。"
    try:
        spec = validate_spec(raw)
    except SpecError as exc:
        # 数据非法 → 让模型改数据，而不是报系统故障（两者处置完全不同）
        return f"报告规格校验未通过：{exc}。请收敛内容后重试。"

    result = runner.run(spec)
    if not result["ok"]:
        return (f"沙箱生成失败（{result['error']}）：{result['message']}。"
                "请如实告知用户生成失败，不要编造产物。")

    files = [
        ("files", (f["filename"], f["data"],
                   "application/pdf" if f["kind"] == "pdf"
                   else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))
        for f in result["files"]
    ]
    try:
        with httpx.Client(timeout=_UPLOAD_TIMEOUT) as client:
            resp = client.post(
                f"{_PLATFORM}/api/artifacts",
                headers={"X-Contract-Version": "1"},
                data={"title": spec["title"], "threadId": thread_id, "createdBy": user_id},
                files=files,
            )
        payload = resp.json()
    except Exception as exc:  # noqa: BLE001 - 上传失败要如实报告，不能让模型以为已交付
        return f"产物已生成但上传平台失败（{type(exc).__name__}: {exc}）。请告知用户稍后重试。"
    if resp.status_code != 200:
        return f"平台拒收产物：{payload.get('message', payload)}。请检查数据后重试。"

    summary = {
        "status": payload.get("status"),
        "report_group": payload.get("report_group"),
        "files": [{"kind": f["kind"], "bytes": f["bytes"], "sha256": f["sha256"][:16] + "…"}
                  for f in payload.get("files", [])],
        "sandbox_elapsed_ms": result.get("elapsedMs"),
        "next": "尚未发布，用户此时无法下载。需调 publish_artifact(report_group) 并经人工批准。",
    }
    return json.dumps(summary, ensure_ascii=False)


@tool
def publish_artifact(report_group: str, config: RunnableConfig, decision_id: str = "") -> str:
    """申请/执行交付物对外发布（L2，必须人工批准）。

    入参 report_group：build_report 返回的组号；decision_id：人工批准后的审批单号（首次留空）。
    出参：首次调用返回 APPROVAL_REQUIRED + 审批单号（此时**未发布**）；
      带已批准单号再调，返回 PUBLISHED + 下载链接。
    纪律：拿到 APPROVAL_REQUIRED 就把单号告诉用户并结束本轮，不要自己反复重试。
    """
    user_id, _ = _identity(config)
    body = {"requested_by": user_id}
    if decision_id:
        body["decision_id"] = decision_id
    try:
        with httpx.Client(timeout=30.0) as client:
            resp = client.post(f"{_PLATFORM}/api/artifacts/{report_group}/publish", json=body)
        payload = resp.json()
    except Exception as exc:  # noqa: BLE001
        # 闸门不可达 → fail-CLOSED：宁可发布不了，也不绕过审批
        return f"发布闸门不可达（{type(exc).__name__}: {exc}），已阻止发布。请稍后重试或联系管理员。"
    if resp.status_code != 200:
        return f"发布被拒绝：{payload.get('message', payload)}"
    return json.dumps(payload, ensure_ascii=False)