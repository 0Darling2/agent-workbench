"""工具面（阶段 1 起，阶段 3 / G3 扩到 MCP 业务工具）。

职责：给主 graph 一组可调用工具。
  - search_docs：制度/政策检索（阶段 2 RAG，进程内直调，不走 MCP）。
  - lookup_inventory：库存数值桩（G1 验链路用；用户裁决阶段 3 不做真库存表，桩保留）。
  - create_ticket / get_ticket / list_tickets：工单域，经 MCP 调 platform 的 Java 业务服务（阶段 3）。
为什么工单走 MCP 而检索不走：检索是 engine 自己的 RAG 能力（进程内）；工单是 platform 的业务写操作，
  必须经 MCP 契约暴露 + Decision Gate 审批，跨服务边界清晰（架构红线：业务在 Java，编排在 Python）。
create_ticket 的审批流（L2）：首次不带 decision_id → 平台登记待审批单 → 人工批准 → 带 decision_id 重试 →
  engine 后端取 HMAC 通行证塞进 MCP 调用 → 平台验签核销 → 建单。token 全程不进模型上下文。
"""

from langchain_core.tools import tool

from app.mcp.client import call_mcp_tool, fetch_approval_token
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
        "（桩数据：用户裁决阶段 3 不做真库存表，此桩保留；真实业务写操作以工单域为准）"
    )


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
    # 注意：MCP 参数名以 platform 的 @Tool 方法形参为准（Spring AI 默认 camelCase：approvalToken/ticketNo），
    # 不是 Python 侧的 snake_case。客户端必须照服务器 schema 的 property 名传参，否则该参数被当 null。
    if not decision_id:
        # 首次：无 token 调 MCP create_ticket → 平台登记审批，返回 APPROVAL_REQUIRED + decision_id。
        return await call_mcp_tool("create_ticket", {**args, "approvalToken": ""})
    # 重试：后端取通行证（不进模型上下文）→ 带 token 调 MCP → 平台验签核销建单。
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
