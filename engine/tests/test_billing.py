"""app/middleware/billing.py 的 usage 提取单测（阶段 7 / G7）。

为什么单测 _extract_usage：计费中间件在真实链路里 fail-open（异常静默），
提取逻辑错了不会报错、只会悄悄漏账——正是最需要单测盯住的"沉默故障"。
（真实链路的 stream_usage 前提已由探针验证：不开 stream_usage 流式聚合 usage=None。）
"""
from __future__ import annotations

from types import SimpleNamespace

from app.middleware.billing import _extract_usage


def _msg(usage=None, model=None):
    """伪造一条 AIMessage 形状的对象（只带被测属性，不依赖 langchain 消息类）。"""
    return SimpleNamespace(usage_metadata=usage,
                           response_metadata={"model_name": model} if model else {})


def test_single_message_with_usage():
    resp = SimpleNamespace(result=_msg({"input_tokens": 100, "output_tokens": 20}, "qwen-plus"))
    usage, model = _extract_usage(resp)
    assert usage == {"input_tokens": 100, "output_tokens": 20}
    assert model == "qwen-plus"


def test_list_result_takes_last_with_usage():
    """result 是消息列表时，从后往前找第一条带 usage 的（最终应答在尾部）。"""
    resp = SimpleNamespace(result=[
        _msg(None),                                             # 中间消息无 usage
        _msg({"input_tokens": 5, "output_tokens": 7}, "qwen-flash"),
    ])
    usage, model = _extract_usage(resp)
    assert usage["input_tokens"] == 5
    assert model == "qwen-flash"   # fallback 发生时记的是实际应答模型


def test_no_usage_returns_none():
    resp = SimpleNamespace(result=_msg(None))
    usage, model = _extract_usage(resp)
    assert usage is None and model == ""


def test_missing_result_attr_does_not_crash():
    """response 连 result 属性都没有 → (None, '')，不许抛（fail-open 前提）。"""
    usage, model = _extract_usage(SimpleNamespace())
    assert usage is None and model == ""
