"""工具面（阶段 1 / G1）。

职责：给主 graph 一个可调用工具，验证"模型决定调工具 → 执行 → 结果回模型"的闭环。
为什么是桩：G1 只验链路不验业务；阶段 3 会把这里换成经 MCP 从 Java business 服务发现的真实工具
（参照教材仓库app/agents/mcp/documentation.py 的挂载方式），桩随之删除。
"""

from langchain_core.tools import tool


@tool
def lookup_inventory(sku: str) -> str:
    """查询指定 SKU 的库存与周转天数。sku 形如 SKU-001。"""
    # G1 桩数据：写死返回，便于断言"工具真的被调到"（返回里带 marker）
    return (
        f"[G1-STUB] {sku}: 库存=120 件, 周转天数=45 天, 仓库=WH-01。"
        "（桩数据：阶段 3 起由 Java 业务库经 MCP 提供真实值）"
    )
