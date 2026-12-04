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