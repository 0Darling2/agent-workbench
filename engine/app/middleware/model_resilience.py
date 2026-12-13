"""模型侧容错中间件（阶段 4 / G4；阶段 5 扩展为**按 preset 建链 + 会话级模型 override**）。

职责：给 agent 的模型调用加 **fallback 链 + 重试 + 故障注入**，对应容错分工红线的"模型故障归 Python middleware"。
参照教材仓库app/agents/middleware/model_fallback.py（ModelFallbackMiddleware 逐个试）+ retry_and_error.py，
但这里用 wrap_model_call 自实现，以便挂一个**可控故障注入开关**做 G4 演示（用户裁决 m03700：模拟故障，不真杀服务）。

fallback 链（用户裁决：百炼内换 + 末跳 DeepSeek）：
  主 qwen-plus（MODEL_NAME）→ 备 qwen-flash（MODEL_FALLBACK，同百炼 key）→ 末跳 deepseek-chat（DEEPSEEK_*，跨平台）。
  末跳仅在 DEEPSEEK_API_KEY 已填（非占位）时加入；否则链止于百炼内，仍可演示 fallback。
  （原拟 qwen-turbo，但本账号 429/403 不可用，实测改 qwen-flash；详见 .env 注释与 wiki/08。）

阶段5 新增：
  - build_chain(primary, fallback)：按 preset 声明的档位建链（audit 用 qwen-flash 主档，省成本）。
  - make_model_resilience(chain, label)：工厂返回绑定该链的中间件；四个 graph 各用自己的链，
    但**共享故障注入开关与观测状态**（G4/G5 都从 /internal/debug/model-status 读证据）。
  - 会话级模型 override：config.configurable.model（经 runtime.context 传入）存在时插到链首，
    对应既有裁决"模型路由切换=L1 通知+计费"（风险可逆，不走 L2 审批）。

为什么模型侧用"重试+换模型"而非熔断：模型 API 故障多为瞬时（限流/超时/单模型不可用），
重试或换一个模型即可自愈；不像业务 DB 挂掉那样需要熔断快速失败。这是两侧容错分工的根本理由（面试点）。
"""
from __future__ import annotations

import asyncio
import os
import threading

from langchain.agents.middleware import wrap_model_call
from langchain_openai import ChatOpenAI

# ---- 故障注入开关 + 观测状态（模块级，调试端点写、模型调用读；所有 preset 共享）----
_lock = threading.Lock()
_fault = {"mode": "none"}          # none / primary_down
_status = {"last_model": None, "last_preset": None, "fallback_events": 0, "attempts": []}
_override_cache: dict[str, ChatOpenAI] = {}   # 会话级 override 模型缓存（同名只建一次）


def set_fault(mode: str) -> dict:
    """调试端点调用：切换模型故障模式（none/primary_down）。"""
    with _lock:
        _fault["mode"] = mode if mode in ("none", "primary_down") else "none"
        _status["attempts"] = []   # 重置观测，便于每次演示干净计数
        _status["fallback_events"] = 0
    return status()


def status() -> dict:
    """回读模型容错观测：最近用的模型/preset、fallback 次数、逐次尝试记录（G4/G5 证据）。"""
    with _lock:
        return {
            "faultMode": _fault["mode"],
            "lastModel": _status["last_model"],
            "lastPreset": _status["last_preset"],
            "fallbackEvents": _status["fallback_events"],
            "chain": [m.model_name for m in _models],
            "attempts": list(_status["attempts"])[-12:],   # 只留最近 12 条，避免膨胀
        }


def _client(model_name: str, base: str | None = None, key: str | None = None) -> ChatOpenAI:
    """建一个模型客户端。temperature=0 评测可复现；timeout=30 防慢调用拖死；
    max_retries=0 关掉客户端自带重试（由本中间件统一管，避免双重试）。
    stream_usage=True（阶段7 计费）：langgraph-api 走流式路径，不开这个开关
    聚合后的 AIMessage.usage_metadata 恒为 None（探针实测），计费中间件就一笔账都记不到。"""
    return ChatOpenAI(
        model=model_name,
        base_url=base or os.environ["OPENAI_BASE_URL"],
        api_key=key or os.environ["OPENAI_API_KEY"],
        temperature=0, timeout=30, max_retries=0, stream_usage=True,
    )


def client_for(model_name: str, base: str | None = None, key: str | None = None) -> ChatOpenAI:
    """公开工厂：给辅助用途（如自动摘要）建模型客户端，复用同一套超时/温度/重试策略。

    为什么公开一个别名而不是让别的模块 import 私有 _client：跨模块用私有名是坏味道，
    摘要中间件（context_budget）需要轻量档客户端，走这个公开入口即可。
    """
    return _client(model_name, base, key)


def build_chain(primary_name: str, fallback_name: str) -> list[ChatOpenAI]:
    """按档位建 fallback 链：主 → 备（同百炼 key）→ 末跳 DeepSeek（仅 key 已填时）。

    为什么末跳要判占位：DEEPSEEK_API_KEY 未填时是 ASCII 占位串 sk-REPLACE...，
    加进链只会每次白失败一轮；用 startswith("sk-REPLACE") 判定（避免中文占位在 PS5.1 GBK 下被 mangling 误判）。
    """
    chain = [_client(primary_name), _client(fallback_name)]
    ds_key = os.environ.get("DEEPSEEK_API_KEY", "")
    if ds_key and not ds_key.startswith("sk-REPLACE"):
        chain.append(_client(
            os.environ.get("DEEPSEEK_MODEL", "deepseek-chat"),
            base=os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1"),
            key=ds_key,
        ))
    return chain


def _build_models() -> list[ChatOpenAI]:
    """默认链（env 档位）：供 status() 展示与向后兼容。"""
    return build_chain(
        os.environ.get("MODEL_NAME", "qwen-plus"),
        os.environ.get("MODEL_FALLBACK", "qwen-flash"),
    )


_models = _build_models()


def _override_model(name: str) -> ChatOpenAI:
    """会话级模型 override：按名字建/取缓存客户端（L1 切换，不改 preset 配置）。"""
    if name not in _override_cache:
        _override_cache[name] = _client(name)
    return _override_cache[name]


async def _run_chain(request, handler, chain: list[ChatOpenAI], label: str):
    """按链顺序试每个模型：故障注入跳过主模型 → 每模型最多 2 次（退避重试）→ 失败 fallback。

    为什么 async：agent 走异步执行路径（异步工具），handler 须 await；
      同步 def 会拿到协程而非结果（G4 首跑模型侧全失败的根因）。
    """
    # 会话级 override：config.configurable.model 经 runtime.context 传进来（无 context_schema 时是 dict）
    ctx = getattr(request.runtime, "context", None)
    override = ctx.get("model") if isinstance(ctx, dict) else None
    if override:
        chain = [_override_model(str(override)), *chain]

    last_err = None
    for idx, model in enumerate(chain):
        name = model.model_name
        # 故障注入：主模型（idx==0）在 primary_down 下必失败，跳过它触发 fallback
        if _fault["mode"] == "primary_down" and idx == 0:
            with _lock:
                _status["fallback_events"] += 1
                _status["attempts"].append({"model": name, "preset": label, "result": "simulated_fault"})
            last_err = RuntimeError("注入故障：主模型不可用（primary_down 模拟）")
            continue
        for attempt in range(2):
            # 重试前退避：429 限流/瞬时故障立即重试无益，等一会儿让配额恢复（指数退避 2s/4s）
            if attempt > 0:
                await asyncio.sleep(2.0 * attempt)
            try:
                resp = await handler(request.override(model=model))
                with _lock:
                    _status["last_model"] = name
                    _status["last_preset"] = label
                    _status["attempts"].append(
                        {"model": name, "preset": label, "result": "ok", "attempt": attempt})
                return resp
            except Exception as e:  # noqa: BLE001 — 模型故障域：任何异常都触发重试/fallback
                last_err = e
                with _lock:
                    _status["attempts"].append(
                        {"model": name, "preset": label,
                         "result": f"error:{type(e).__name__}", "attempt": attempt})
        with _lock:
            _status["fallback_events"] += 1   # 这个模型彻底失败，记一次 fallback
    raise last_err if last_err else RuntimeError("模型链为空")


def make_model_resilience(chain: list[ChatOpenAI], label: str = "default"):
    """工厂：返回绑定指定链的 wrap_model_call 中间件（阶段5 每个 preset/graph 各一条链）。

    为什么用工厂而非模块级单例：四个 graph 档位不同（audit 主档 qwen-flash），
    但故障注入与观测要共享（一处开关、一处证据），所以链按 preset 建、状态留模块级。
    """
    @wrap_model_call
    async def _middleware(request, handler):
        return await _run_chain(request, handler, chain, label)
    return _middleware


# 默认中间件（env 链）：向后兼容阶段4 的单 graph 用法
model_resilience = make_model_resilience(_models, "default")
