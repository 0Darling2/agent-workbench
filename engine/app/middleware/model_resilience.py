"""模型侧容错中间件（阶段 4 / G4）。

职责：给 agent 的模型调用加 **fallback 链 + 重试 + 故障注入**，对应容错分工红线的"模型故障归 Python middleware"。
参照教材仓库app/agents/middleware/model_fallback.py（ModelFallbackMiddleware 逐个试）+ retry_and_error.py，
但这里用 wrap_model_call 自实现，以便挂一个**可控故障注入开关**做 G4 演示（用户裁决 m03700：模拟故障，不真杀服务）。

fallback 链（用户裁决：百炼内换 + 末跳 DeepSeek）：
  主 qwen-plus（MODEL_NAME）→ 备 qwen-flash（MODEL_FALLBACK，同百炼 key）→ 末跳 deepseek-chat（DEEPSEEK_*，跨平台）。
  末跳仅在 DEEPSEEK_API_KEY 已填（非占位）时加入；否则链止于百炼内，仍可演示 fallback。
  （原拟 qwen-turbo，但本账号 429/403 不可用，实测改 qwen-flash；详见 .env 注释与 wiki/08。）

为什么模型侧用"重试+换模型"而非熔断：模型 API 故障多为瞬时（限流/超时/单模型不可用），
重试或换一个模型即可自愈；不像业务 DB 挂掉那样需要熔断快速失败。这是两侧容错分工的根本理由（面试点）。

故障注入：set_fault("primary_down") 让主模型每次必失败 → 触发 fallback 到 qwen-flash（或 deepseek），
演示"主模型挂了 agent 仍能用备选模型答题"。status() 回读最近用了哪个模型/fallback 次数，作 G4 证据。
"""
from __future__ import annotations

import asyncio
import os
import threading

from langchain.agents.middleware import wrap_model_call
from langchain_openai import ChatOpenAI

# ---- 故障注入开关 + 观测状态（模块级，调试端点写、模型调用读）----
_lock = threading.Lock()
_fault = {"mode": "none"}          # none / primary_down
_status = {"last_model": None, "fallback_events": 0, "attempts": []}


def set_fault(mode: str) -> dict:
    """调试端点调用：切换模型故障模式（none/primary_down）。"""
    with _lock:
        _fault["mode"] = mode if mode in ("none", "primary_down") else "none"
        _status["attempts"] = []   # 重置观测，便于每次演示干净计数
        _status["fallback_events"] = 0
    return status()


def status() -> dict:
    """回读模型容错观测：最近用的模型、fallback 次数、逐次尝试记录（G4 证据）。"""
    with _lock:
        return {
            "faultMode": _fault["mode"],
            "lastModel": _status["last_model"],
            "fallbackEvents": _status["fallback_events"],
            "chain": [m.model_name for m in _models],
            "attempts": list(_status["attempts"])[-12:],   # 只留最近 12 条，避免膨胀
        }


def _build_models() -> list[ChatOpenAI]:
    """按 env 构建 fallback 链。timeout/max_retries 在客户端层设短，重试交给本中间件统一管。"""
    base = os.environ["OPENAI_BASE_URL"]
    key = os.environ["OPENAI_API_KEY"]
    primary_name = os.environ.get("MODEL_NAME", "qwen-plus")
    fallback_name = os.environ.get("MODEL_FALLBACK", "qwen-flash")
    # temperature=0 评测可复现；timeout=30 防慢调用拖死；max_retries=0 关掉客户端自带重试（由中间件管，避免双重试）
    chain = [
        ChatOpenAI(model=primary_name, base_url=base, api_key=key, temperature=0, timeout=30, max_retries=0),
        ChatOpenAI(model=fallback_name, base_url=base, api_key=key, temperature=0, timeout=30, max_retries=0),
    ]
    ds_key = os.environ.get("DEEPSEEK_API_KEY", "")
    # 末跳 DeepSeek：仅当 key 已填（非空、非 ASCII 占位串）才加入，否则链止于百炼内。
    # 用 ASCII 占位标记 sk-REPLACE 判定（避免中文占位在 PS5.1 GBK 解码下被 mangling 而误判已填）。
    if ds_key and not ds_key.startswith("sk-REPLACE"):
        chain.append(ChatOpenAI(
            model=os.environ.get("DEEPSEEK_MODEL", "deepseek-chat"),
            base_url=os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1"),
            api_key=ds_key, temperature=0, timeout=30, max_retries=0,
        ))
    return chain


_models = _build_models()


@wrap_model_call
async def model_resilience(request, handler):
    """模型容错：故障注入 + 逐模型重试 + fallback。

    机制：按链顺序试每个模型；主模型在 primary_down 故障下直接判失败（模拟 API 不可用）；
    每个模型最多试 2 次（瞬时故障重试），仍失败则 fallback 到下一个；记录用了哪个模型供观测。
    为什么自实现而非直接用 ModelFallbackMiddleware：要挂故障注入开关 + 记录 fallback 证据做 G4 演示，
    自实现 wrap_model_call 能完全控制这两点（语义与教材仓库的逐个试 fallback 一致）。
    为什么 async：agent 走异步执行路径（异步工具），handler 须 await；同步 def 会拿到协程而非结果（G4 首跑模型侧全失败的根因）。
    """
    last_err = None
    for idx, model in enumerate(_models):
        name = model.model_name
        # 故障注入：主模型（idx==0）在 primary_down 下必失败，跳过它触发 fallback
        if _fault["mode"] == "primary_down" and idx == 0:
            with _lock:
                _status["fallback_events"] += 1
                _status["attempts"].append({"model": name, "result": "simulated_fault"})
            last_err = RuntimeError("注入故障：主模型不可用（primary_down 模拟）")
            continue
        # 每个模型最多试 2 次（重试瞬时故障）；成功即返回，失败则落到下一个模型
        for attempt in range(2):
            # 重试前退避：429 限流/瞬时故障立即重试无益，等一会儿让配额恢复（指数退避 2s/4s）
            if attempt > 0:
                await asyncio.sleep(2.0 * attempt)
            try:
                resp = await handler(request.override(model=model))
                with _lock:
                    _status["last_model"] = name
                    _status["attempts"].append({"model": name, "result": "ok", "attempt": attempt})
                return resp
            except Exception as e:  # noqa: BLE001 — 模型故障域：任何异常都触发重试/fallback
                last_err = e
                with _lock:
                    _status["attempts"].append(
                        {"model": name, "result": f"error:{type(e).__name__}", "attempt": attempt})
        with _lock:
            _status["fallback_events"] += 1   # 这个模型彻底失败，记一次 fallback
    # 整条链都失败：抛出最后一个错误（上层 ToolError/agent 会转成可读消息）
    raise last_err if last_err else RuntimeError("模型链为空")