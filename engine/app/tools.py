"""工具面（阶段 1 / G1）。

职责：给主 graph 一个可调用工具，验证"模型决定调工具 → 执行 → 结果回模型"的闭环。
为什么是桩：G1 只验链路不验业务；阶段 3 会把这里换成经 MCP 从 Java business 服务发现的真实工具
（参照教材仓库app/agents/mcp/documentation.py 的挂载方式），桩随之删除。
"""

from langchain_core.tools import tool

from app.rag.retrieve import search as rag_search


@tool
def search_docs(query: str, user_id: str = "u_ops_alice",
                thread_id: str = "t_chat_demo") -> str:
    """检索企业制度/政策/口径文档，返回带 doc_id 溯源的原文片段。query 为自然语言问题。
    user_id/thread_id 为隔离三元组的前两腿：阶段 2 暂由调用方声明（评测/演示用），
    阶段 3 起改由 platform 认证上下文注入，模型不得自填身份（越权防线）。"""
    result = rag_search(user_id, thread_id, query, top_k=3)
    if not result["hits"]:
        return "检索结果为空：当前身份/会话下无授权文档，或问题与语料无关。不得编造条文。"
    lines = [f"[{h['document_id']}] {h['text']}" for h in result["hits"]]
    tail = "" if result["reranked"] else "（重排服务降级，本次按 RRF 序返回）"
    return "\n---\n".join(lines) + tail


@tool
def lookup_inventory(sku: str) -> str:
    """查询指定 SKU 的库存与周转天数。sku 形如 SKU-001。"""
    # G1 桩数据：写死返回，便于断言"工具真的被调到"（返回里带 marker）
    return (
        f"[G1-STUB] {sku}: 库存=120 件, 周转天数=45 天, 仓库=WH-01。"
        "（桩数据：阶段 3 起由 Java 业务库经 MCP 提供真实值）"
    )
