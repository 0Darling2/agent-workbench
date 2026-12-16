"""工具面（阶段 1 起，阶段 3 / G3 扩 MCP 工单，E4 扩业务取数 + 认证注入）。

职责：给主 graph 一组可调用工具。
  - search_docs：制度/政策检索（阶段 2 RAG，进程内直调，不走 MCP）。E4 起身份由 platform 认证上下文
    经 RunnableConfig 注入（模型不得自填身份，越权防线）；隔离改 user+document 两元（用户裁决 m02936）。
  - query_value/trend/rank/share/compare/default/turnover：业务分析域取数（E4，语义专工具），
    经 MCP 调 platform 的 Java BusinessQueryService（读 V4 冻结业务库，全 L0 只读）。替换原 lookup_inventory 桩。
  - create_ticket / get_ticket / list_tickets：工单域，经 MCP 调 platform（阶段 3，create 为 L2 需审批）。
为什么业务取数/工单走 MCP 而检索不走：检索是 engine 自己的 RAG 能力（进程内）；业务数据与写操作在 platform
  （Java），必须经 MCP 契约暴露，跨服务边界清晰（架构红线：业务在 Java，编排在 Python）。
create_ticket 的审批流（L2）：首次不带 decision_id → 平台登记待审批单 → 人工批准 → 带 decision_id 重试 →
  engine 后端取 HMAC 通行证塞进 MCP 调用 → 平台验签核销 → 建单。token 全程不进模型上下文。
MCP 参数名以 platform @Tool 形参为准（Spring AI camelCase：asOf/warehouse1/warehouse2/approvalToken/ticketNo），
  客户端 wrapper 必须照服务器 schema 传参（G3 camelCase 教训）。
"""

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from app.mcp.client import call_mcp_tool, fetch_approval_token
from app.rag.embeddings import EmbedUnavailableError
from app.rag.retrieve import search as rag_search


@tool
def search_docs(query: str, config: RunnableConfig) -> str:
    """检索企业制度/政策/口径文档，返回带 doc_id 溯源的原文片段。query 为自然语言问题。
    身份（user_id）由 platform 认证上下文经 RunnableConfig 注入，模型不得自填（越权防线）。
    隔离按 user+document 两元（E4 用户裁决 m02936）：同一用户在任何会话都能检索其授权文档；
    他人文档查不到（user 腿独立承担越权防线）。config 参数由 langchain 自动注入，不进工具 schema。"""
    cfg = (config or {}).get("configurable") or {}
    user_id = cfg.get("user_id", "u_ops_alice")
    # P3（裁决 m11641）：向量化重试耗尽时如实报"检索暂不可用"给模型转述——
    # 为什么不让异常裸飞出工具：异常栈会被 ToolNode 截获成通用错误串，模型拿不到"稍后再试"
    # 这类可转述的中文语义，容易向用户瞎解释；也绝不返回空串（空结果会被模型说成"查无此文"=假事实）。
    try:
        result = rag_search(user_id, query, top_k=3)
    except EmbedUnavailableError:
        return ("检索暂不可用：向量化服务重试后仍无响应（外部依赖故障，非无结果）。"
                "请如实告知用户稍后再试，不得编造检索结果。")
    if not result["hits"]:
        return "检索结果为空：当前身份下无授权文档，或问题与语料无关。不得编造条文。"
    lines = [f"[{h['document_id']}] {h['text']}" for h in result["hits"]]
    tail = "" if result["reranked"] else "（重排服务降级，本次按 RRF 序返回）"
    return "\n---\n".join(lines) + tail


# ---- E4 业务取数七工具（语义专工具，经 MCP 调 platform BusinessQueryService，全 L0 只读）----
# 为什么每个语义一个工具而非万能 SQL：模型按意图选工具，参数面窄、可审计、程序判分易抽取。
# 这些 wrapper 是 MCP-backed（名字与 platform @Tool 一致），受 registry 启停控制（不在 _LOCAL_TOOLS）。

@tool
async def query_value(warehouse: str, sku: str, asOf: str = "") -> str:
    """查值：某仓库某 SKU 在某绝对日期的库存件数。warehouse 可给 WH-EAST/华东仓/wheast；
    sku 形如 SKU-001；asOf 形如 2026-12-05（留空=参考日 2026-12-05）。"""
    return await call_mcp_tool("query_value", {"warehouse": warehouse, "sku": sku, "asOf": asOf})


@tool
async def query_trend(warehouse: str, sku: str) -> str:
    """走势：某仓库某 SKU 在冻结区间（2026-11-06..2026-12-05）的逐日库存序列。
    返回完整 30 天序列，回答时须逐日完整转述（日期:值），不得只给摘要。"""
    return await call_mcp_tool("query_trend", {"warehouse": warehouse, "sku": sku})


@tool
async def query_rank(k: int = 3) -> str:
    """排行：周转最慢（滞销）的 top-k 个 SKU（仅有销量者，按周转天数降序）。k 留空=3。
    回答时须保持返回的 SKU 顺序。"""
    return await call_mcp_tool("query_rank", {"k": k})


@tool
async def query_share(warehouse: str, sku: str, asOf: str = "") -> str:
    """占比：某仓库某 SKU 库存占该 SKU 全仓库存的百分比（同绝对日期）。asOf 留空=2026-12-05。"""
    return await call_mcp_tool("query_share", {"warehouse": warehouse, "sku": sku, "asOf": asOf})


@tool
async def query_compare(warehouse1: str, warehouse2: str, sku: str, asOf: str = "") -> str:
    """对比：同一 SKU 同一绝对日期，warehouse1 比 warehouse2 的库存多多少件（差值=wh1 减 wh2，可为负）。
    asOf 留空=2026-12-05。"""
    return await call_mcp_tool("query_compare",
                               {"warehouse1": warehouse1, "warehouse2": warehouse2,
                                "sku": sku, "asOf": asOf})


@tool
async def query_default(sku: str) -> str:
    """默认值：某 SKU 的安全库存默认件数。sku 形如 SKU-001。"""
    return await call_mcp_tool("query_default", {"sku": sku})


@tool
async def query_turnover(warehouse: str, sku: str) -> str:
    """周转：某仓库某 SKU 的库存周转天数。无销量（滞销 SKU）→ 无定义，须如实报告无数据，不得编造数值。"""
    return await call_mcp_tool("query_turnover", {"warehouse": warehouse, "sku": sku})


@tool
async def create_ticket(title: str, description: str = "", priority: str = "normal",
                        requester: str = "u_ops_alice", decision_id: str = "") -> str:
    """创建工单（L2 写操作，需人工审批）。title 工单标题；description 详情；priority 优先级
    (low/normal/high/urgent)；requester 申请人。
    审批流：首次调用不传 decision_id，会返回"待审批"及一个 decision_id；请提示用户去批准；
    用户批准后，带同一个 decision_id 与完全相同的 title/description/priority/requester 再次调用即可建单。
    为什么参数必须一致：审批通行证绑定参数摘要，改一个字都会验签失败（防"批 A 做 B"）。"""
    args = {"title": title, "description": description,
            "priority": priority, "requester": requester}
    if not decision_id:
        return await call_mcp_tool("create_ticket", {**args, "approvalToken": ""})
    try:
        token = await fetch_approval_token(decision_id)
    except Exception as exc:  # noqa: BLE001 — 未批准/已用/过期都如实告知，不伪造成功
        return f"取审批通行证失败（决策 {decision_id} 可能未批准/已使用/已过期）：{exc}"
    return await call_mcp_tool("create_ticket", {**args, "approvalToken": token})


@tool
async def get_ticket(ticket_no: str) -> str:
    """按工单号查工单详情（L0 只读，无需审批）。ticket_no 形如 TK-20261204-0001。"""
    return await call_mcp_tool("get_ticket", {"ticketNo": ticket_no})


@tool
async def list_tickets(status: str = "") -> str:
    """列工单（L0 只读，无需审批）。status 可选过滤 open/assigned/closed，留空=全部。"""
    return await call_mcp_tool("list_tickets", {"status": status})