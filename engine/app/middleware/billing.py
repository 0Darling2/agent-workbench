"""计费上报中间件（阶段 7 / G7，用户裁决 m07906：可观测 = 计费表 + 一页数字表）。

职责：每次模型调用完成后，把"哪个会话/哪个 preset/哪个模型/多少 token"上报 platform 计费表。
钱怎么算不归 engine 管——单价在 platform 的 billing_model_price 表（数据归属红线：计费属平台业务数据）。

设计取舍：
- 挂在中间件栈**最外层**（agent_factory 里排第一）：model_resilience 兜底换模型后，
  这里看到的是"实际应答的那个模型"的 usage（response_metadata.model_name），fallback 的钱记在兜底档头上。
- fail-open：上报失败静默放过（同 rerank 降级哲学）——计费是旁路可观测，不许把主聊天链路带崩。
  代价是丢账可查不可补，演示规模可接受；生产要换成本地缓冲重试（wiki/11 边界如实记录）。
- 子代理/异步深研透传父 thread_id（task_tool/async_tasks 都拷贝 configurable），
  所以"单任务成本"按 thread_id 聚合时，子代理花的钱自然归到同一任务头上。
"""
from __future__ import annotations

import os

import httpx
from langchain.agents.middleware import wrap_model_call

_PLATFORM = os.environ.get("PLATFORM_BASE_URL", "http://127.0.0.1:8080")  # 普通 REST，不是 MCP 地址


def _extract_usage(response) -> tuple[dict | None, str]:
    """从 ModelResponse.result（AIMessage 或消息列表）里取 usage_metadata 与实际应答模型名。

    流式聚合后的最终 AIMessage 带 usage_metadata={input_tokens,output_tokens,total_tokens}
    与 response_metadata.model_name；取不到就返回 (None, "")，调用方跳过上报。
    """
    result = getattr(response, "result", None)
    msgs = result if isinstance(result, list) else [result]
    for msg in reversed(msgs):
        usage = getattr(msg, "usage_metadata", None)
        if usage:
            meta = getattr(msg, "response_metadata", None) or {}
            return dict(usage), str(meta.get("model_name") or "")
    return None, ""


def make_billing_middleware():
    """造一个计费上报中间件（wrap_model_call，异步）。无参：preset 从 configurable 读，不靠闭包。"""

    @wrap_model_call
    async def billing_reporter(request, handler):
        response = await handler(request)
        try:
            usage, model = _extract_usage(response)
            if not usage:
                return response  # 没有 usage 就不上报（宁缺毋假账）
            # 会话身份从 langgraph 运行上下文取（thread_id/preset 都是 platform 在 configurable 里注入的）
            from langgraph.config import get_config

            cfg = (get_config() or {}).get("configurable", {})
            payload = {
                "threadId": str(cfg.get("thread_id") or ""),
                "preset": str(cfg.get("preset") or "opsintel"),
                "model": model or str(getattr(request.model, "model_name", "") or "unknown"),
                "inputTokens": int(usage.get("input_tokens") or 0),
                "outputTokens": int(usage.get("output_tokens") or 0),
            }
            async with httpx.AsyncClient(timeout=5) as client:
                await client.post(
                    f"{_PLATFORM}/api/billing/usage",
                    json=payload,
                    headers={"X-Contract-Version": "1"},  # 契约②：写路径强制版本头
                )
        except Exception:
            pass  # fail-open：计费失败不影响主链路（边界见文件头）
        return response

    return billing_reporter
