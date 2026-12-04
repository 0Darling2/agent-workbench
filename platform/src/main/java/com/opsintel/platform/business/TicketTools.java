package com.opsintel.platform.business;

import java.util.LinkedHashMap;
import java.util.Map;

import org.springframework.ai.tool.annotation.Tool;
import org.springframework.ai.tool.annotation.ToolParam;
import org.springframework.stereotype.Component;

import com.opsintel.platform.gate.ApprovalService;

/**
 * 工单 MCP 工具面（阶段 3 / G3）。这里的 @Tool 方法经 McpConfig 注册到 MCP server，
 * engine 通过 streamable HTTP /mcp 发现并调用——这就是"Java 业务系统作为 MCP 工具源"的落点。
 *
 * 职责：把业务服务包装成模型可调用的工具，并在写操作里嵌入 Decision Gate。
 * 为什么 create_ticket 自己登记审批而不是 engine 登记：让"申请审批"与"参数摘要绑定"发生在
 *   同一处（参数刚进 MCP 边界就算摘要），engine 无法绕过或伪造摘要。
 *
 * 三个工具的权限级别（与 tool_registry 一致）：
 *   create_ticket = L2（写，需通行证）；get_ticket / list_tickets = L0（读，自动）。
 */
@Component
public class TicketTools {

    private final TicketService tickets;
    private final ApprovalService approval;

    public TicketTools(TicketService tickets, ApprovalService approval) {
        this.tickets = tickets;
        this.approval = approval;
    }

    /** 创建工单（L2）。两段式：
     *  ① 无 approval_token → 登记 pending 审批，返回 APPROVAL_REQUIRED + decision_id（不写业务库）；
     *  ② 带 approval_token → 验签核销通过后才真正建单。
     *  绕审批用例（G3 断言2）：无 token / 伪造 token / 篡改参数 → 这里拒绝，ticket 表零写入。 */
    @Tool(name = "create_ticket", description = "创建工单（L2 写操作，需审批通行证）。"
            + "首次不带 approval_token 调用会返回 APPROVAL_REQUIRED 与 decision_id；"
            + "人工批准后带 decision_id 重试即可建单。")
    public Map<String, Object> createTicket(
            @ToolParam(description = "工单标题") String title,
            @ToolParam(description = "问题描述", required = false) String description,
            @ToolParam(description = "优先级 low/normal/high/urgent", required = false) String priority,
            @ToolParam(description = "发起人工号，如 u_ops_alice") String requester,
            @ToolParam(description = "审批通行证；首次申请留空", required = false) String approvalToken) {
        // 规范化参数：两条分支用同一份规范化结果算摘要，保证申请/核销摘要一致（绑定不被 null 差异破坏）
        Map<String, Object> args = new LinkedHashMap<>();
        args.put("title", title);
        args.put("description", description == null ? "" : description);
        args.put("priority", priority == null ? "normal" : priority);
        args.put("requester", requester);

        if (approvalToken == null || approvalToken.isBlank()) {
            // 分支①：登记审批，不执行业务写
            return approval.requestApproval("create_ticket", args, requester);
        }
        // 分支②：验签 + 核销（任何一关不过抛 SecurityException，MCP 转成工具错误回给 engine）
        String digest = approval.computeArgsDigest(args);
        approval.verifyAndConsume(approvalToken, "create_ticket", digest);
        return tickets.createTicket(title, (String) args.get("description"),
                (String) args.get("priority"), requester);
    }

    /** 按单号查工单（L0 读，无需审批）。 */
    @Tool(name = "get_ticket", description = "按工单号查询工单详情，如 TK-20261204-0001。")
    public Object getTicket(@ToolParam(description = "工单号") String ticketNo) {
        Map<String, Object> t = tickets.getTicket(ticketNo);
        return t == null ? Map.of("status", "NOT_FOUND", "ticket_no", ticketNo) : t;
    }

    /** 按状态列工单（L0 读，无需审批）。status 留空列全部。 */
    @Tool(name = "list_tickets", description = "按状态列出工单（open/assigned/closed），留空列全部。")
    public Object listTickets(
            @ToolParam(description = "状态过滤 open/assigned/closed，留空列全部", required = false) String status) {
        return tickets.listTickets(status);
    }
}