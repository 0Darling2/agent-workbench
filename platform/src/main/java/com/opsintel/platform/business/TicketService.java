package com.opsintel.platform.business;

import java.time.LocalDate;
import java.time.format.DateTimeFormatter;
import java.util.List;
import java.util.Map;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/**
 * 工单业务服务（阶段 3 / G3，唯一业务域，用户裁决 m02211）。
 *
 * 职责：工单的增查改 + 状态机流转。所有写操作都在事务里（@Transactional），
 *   状态合法性由数据库 CHECK 约束兜底（V3 迁移钉死 open/assigned/closed），应用层再做一道前置校验。
 * 为什么 JdbcTemplate 不用 JPA：与 EvalStore 同哲学——SQL 透明可审计，面试能指着 SQL 讲事务与约束；
 *   工单表结构简单，ORM 的懒加载/脏检查反而是负担。
 * 数据归属红线：工单落 platform 库；engine 经 MCP 调到这里，不直接碰库。
 */
@Service
public class TicketService {

    private final JdbcTemplate jdbc;

    public TicketService(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    /** 创建工单（L2 写操作，调用前 ApprovalService 已验签核销）。
     *  单号 TK-<yyyyMMdd>-<4位序号>：序号取当日已有工单数+1，UNIQUE 约束防并发撞号。
     *  为什么单号不用自增 id：人类可读、对外引用稳定，id 是内部物理键不外泄。 */
    @Transactional
    public Map<String, Object> createTicket(String title, String description, String priority, String requester) {
        String date = LocalDate.now().format(DateTimeFormatter.BASIC_ISO_DATE);
        Integer count = jdbc.queryForObject(
                "SELECT count(*) FROM ticket WHERE ticket_no LIKE ?", Integer.class, "TK-" + date + "-%");
        String ticketNo = String.format("TK-%s-%04d", date, (count == null ? 0 : count) + 1);
        jdbc.update("INSERT INTO ticket(ticket_no, title, description, priority, status, requester)"
                        + " VALUES (?,?,?,?, 'open', ?)",
                ticketNo, title, description == null ? "" : description,
                priority == null ? "normal" : priority, requester);
        return Map.of("status", "CREATED", "ticket_no", ticketNo, "title", title,
                "priority", priority == null ? "normal" : priority, "requester", requester);
    }

    /** 按单号查工单（L0 读操作，无需审批）。查不到返回 null，由工具层转成友好提示。 */
    public Map<String, Object> getTicket(String ticketNo) {
        List<Map<String, Object>> rows = jdbc.queryForList(
                "SELECT ticket_no, title, description, priority, status, requester, assignee,"
                        + " created_at, updated_at FROM ticket WHERE ticket_no=?", ticketNo);
        return rows.isEmpty() ? null : rows.get(0);
    }

    /** 按状态列工单（L0 读操作）。status 传 null/空则列全部；按创建时间倒序，新单在前。 */
    public List<Map<String, Object>> listTickets(String status) {
        if (status == null || status.isBlank()) {
            return jdbc.queryForList(
                    "SELECT ticket_no, title, priority, status, requester, created_at FROM ticket"
                            + " ORDER BY created_at DESC");
        }
        return jdbc.queryForList(
                "SELECT ticket_no, title, priority, status, requester, created_at FROM ticket"
                        + " WHERE status=? ORDER BY created_at DESC", status);
    }
}