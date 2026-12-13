package com.opsintel.platform.gate;

import java.util.List;
import java.util.Map;
import java.util.UUID;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * 决策台账 REST 面（阶段 3 / G3）。给人工审批人用的入口（阶段3 无前端，用 curl/脚本演示）。
 *
 * 职责：批准/拒绝审批单、取回通行证、列台账。
 * 为什么批准走 REST 而不是 MCP：审批是"人"的动作，不该暴露给模型当工具调（否则模型能自己批自己，
 *   Decision Gate 形同虚设）。模型只能"申请"（经 MCP create_ticket 无 token 分支），批准权在人手里。
 * 契约：X-Contract-Version=1（与既有 REST 一致）。
 */
@RestController
@RequestMapping("/api/decisions")
public class DecisionController {

    private final ApprovalService approval;
    private final JdbcTemplate jdbc;

    public DecisionController(ApprovalService approval, JdbcTemplate jdbc) {
        this.approval = approval;
        this.jdbc = jdbc;
    }

    /** 人工批准：body {decided_by}。批准即签发通行证（同事务）。 */
    @PostMapping("/{id}/approve")
    public Map<String, Object> approve(@PathVariable("id") UUID id,
                                       @RequestBody Map<String, String> body) {
        approval.approve(id, body.getOrDefault("decided_by", "u_reviewer"));
        return Map.of("decision_id", id.toString(), "status", "approved");
    }

    /** 人工拒绝：pending → rejected（不签发通行证）。 */
    @PostMapping("/{id}/reject")
    public Map<String, Object> reject(@PathVariable("id") UUID id,
                                      @RequestBody Map<String, String> body) {
        jdbc.update("UPDATE decision_ledger SET status='rejected', decided_by=?, decided_at=now()"
                + " WHERE decision_id=? AND status='pending'",
                body.getOrDefault("decided_by", "u_reviewer"), id);
        return Map.of("decision_id", id.toString(), "status", "rejected");
    }

    /** 取回通行证（engine 后端调，token 不进模型上下文）。仅 approved/未核销/未过期才返回。 */
    @GetMapping("/{id}/token")
    public Map<String, Object> token(@PathVariable("id") UUID id) {
        return Map.of("decision_id", id.toString(), "token", approval.getToken(id));
    }

    /** 通用 L2 闸门（阶段5 replan 用）：engine 侧的写操作也走同一套审批台账与通行证机制。
     *  body {tool_name, args, decision_id?, requested_by}
     *  - 无 decision_id：申请审批 → 返回 APPROVAL_REQUIRED + decision_id（此刻不执行任何写）。
     *  - 有 decision_id：平台内部取通行证 + 验签 + 核销 → 返回 APPROVED（或 DENIED + 原因）。
     *  为什么不让 engine 拿 token：replan 的执行方是 engine 自己，没有 MCP 服务端替它验签，
     *    所以把"取证→验签→核销"整段留在平台内完成，engine 只拿一个结果——token 永不进模型上下文。
     *  为什么复用 ApprovalService 而不另造一套：L2 的语义（人工裁决、一次性、绑参数、可审计）
     *    与建单完全相同，复用同一台账才能"每条 L2 写操作都有据可查"（G3/G5 共用一套证据）。 */
    @PostMapping("/gate")
    public Map<String, Object> gate(@RequestBody Map<String, Object> body) {
        String toolName = String.valueOf(body.getOrDefault("tool_name", ""));
        String requestedBy = String.valueOf(body.getOrDefault("requested_by", "u_ops_alice"));
        Object decisionId = body.get("decision_id");
        if (toolName.isBlank()) {
            return Map.of("status", "ERROR", "message", "tool_name 不能为空");
        }
        // 参数类型校验（m07906 批办）：args 必须是 JSON 对象。传字符串/数组时旧代码在 try 块外强转
        // 直接 500 抛栈，错误信息还会误导成"闸门不可达"；现在结构化 DENIED——fail-CLOSED 且可读。
        Object rawArgs = body.getOrDefault("args", Map.of());
        if (!(rawArgs instanceof Map<?, ?>)) {
            return Map.of("status", "DENIED",
                    "message", "args 必须是 JSON 对象，实际收到: " + rawArgs.getClass().getSimpleName());
        }
        @SuppressWarnings("unchecked")
        Map<String, Object> args = (Map<String, Object>) rawArgs;
        if (decisionId == null || String.valueOf(decisionId).isBlank()) {
            return approval.requestApproval(toolName, args, requestedBy);
        }
        try {
            UUID id = UUID.fromString(String.valueOf(decisionId));
            String token = approval.getToken(id);   // 仅 approved/未核销/未过期才给
            approval.verifyAndConsume(token, toolName, approval.computeArgsDigest(args));
            return Map.of("status", "APPROVED", "decision_id", id.toString());
        } catch (RuntimeException ex) {
            // 验签失败/已核销/过期/参数被篡改 → 结构化拒绝（不抛栈给 engine，便于模型如实转达）
            return Map.of("status", "DENIED", "decision_id", String.valueOf(decisionId),
                    "message", String.valueOf(ex.getMessage()));
        }
    }

    /** 列台账（新→旧）：审计回放 + 面试演示"每条 L2 写操作都有据可查"。
     *  payload ::text 解包（与 EvalStore 同哲学，防 PGobject 漏给前端）。 */
    @GetMapping
    public List<Map<String, Object>> list() {
        return jdbc.queryForList(
                "SELECT decision_id, level, tool_name, requested_by, status, decided_by,"
                        + " payload::text AS payload, created_at, decided_at, used_at"
                        + " FROM decision_ledger ORDER BY created_at DESC");
    }
}