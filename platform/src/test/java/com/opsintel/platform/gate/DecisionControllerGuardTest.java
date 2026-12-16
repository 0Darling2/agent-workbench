package com.opsintel.platform.gate;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;

import java.util.Map;
import java.util.UUID;

import org.junit.jupiter.api.Test;
import org.springframework.http.ResponseEntity;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.web.server.ResponseStatusException;

import com.opsintel.platform.auth.AuthInterceptor;

/**
 * DecisionController 两扇门单测（2026-12-17 全量上锁）。
 * 人门（approve/reject/列台账）：无 admin 角色 → 403，且不得触达 ApprovalService/JdbcTemplate
 *   （构造时传 null 依赖即是证据：守卫若漏在依赖后调用会 NPE，测试会爆红）。
 * 机器门（gate/token）：缺/错契约头 X-Contract-Version → 400，且不得触达 ApprovalService。
 * 审批人身份（2026-12-17 补）：只认认证层写入的 authUsername，请求体不再决定 decided_by。
 */
class DecisionControllerGuardTest {

    private final DecisionController controller = new DecisionController(null, null);
    private final UUID anyId = UUID.randomUUID();

    private static MockHttpServletRequest asRole(String role) {
        MockHttpServletRequest req = new MockHttpServletRequest();
        if (role != null) req.setAttribute(AuthInterceptor.ATTR_ROLE, role);
        return req;
    }

    private static MockHttpServletRequest asAdmin(String username) {
        MockHttpServletRequest req = asRole("admin");
        if (username != null) req.setAttribute(AuthInterceptor.ATTR_USERNAME, username);
        return req;
    }

    @Test
    void approveWithoutAdminIs403() {
        ResponseEntity<?> r = controller.approve(anyId, asRole(null));
        assertNotNull(r);
        assertEquals(403, r.getStatusCode().value());
    }

    @Test
    void approveWithUserRoleIs403() {
        ResponseEntity<?> r = controller.approve(anyId, asRole("user"));
        assertEquals(403, r.getStatusCode().value());
    }

    @Test
    void rejectWithoutAdminIs403() {
        ResponseEntity<?> r = controller.reject(anyId, asRole("user"));
        assertNotNull(r);
        assertEquals(403, r.getStatusCode().value());
    }

    @Test
    void approveRecordsAuthenticatedUsername() {
        ApprovalService approval = mock(ApprovalService.class);
        DecisionController c = new DecisionController(approval, null);
        ResponseEntity<?> r = c.approve(anyId, asAdmin("ops_admin"));
        assertEquals(200, r.getStatusCode().value());
        verify(approval).approve(anyId, "ops_admin");
    }

    @Test
    void rejectRecordsAuthenticatedUsername() {
        JdbcTemplate jdbc = mock(JdbcTemplate.class);
        DecisionController c = new DecisionController(null, jdbc);
        ResponseEntity<?> r = c.reject(anyId, asAdmin("ops_admin"));
        assertEquals(200, r.getStatusCode().value());
        verify(jdbc).update(anyString(), eq("ops_admin"), eq(anyId));
    }

    @Test
    void approveWithAdminRoleButMissingUsernameIs401() {
        ResponseStatusException ex = assertThrows(ResponseStatusException.class,
                () -> controller.approve(anyId, asAdmin(null)));
        assertEquals(401, ex.getStatusCode().value());
    }

    @Test
    void listWithoutAdminIs403() {
        ResponseEntity<?> r = controller.list(asRole(null));
        assertNotNull(r);
        assertEquals(403, r.getStatusCode().value());
    }

    @Test
    void gateWithoutContractHeaderIs400() {
        ResponseStatusException ex = assertThrows(ResponseStatusException.class,
                () -> controller.gate(null, Map.of("tool_name", "replan", "args", Map.of())));
        assertEquals(400, ex.getStatusCode().value());
    }

    @Test
    void gateWithWrongContractVersionIs400() {
        ResponseStatusException ex = assertThrows(ResponseStatusException.class,
                () -> controller.gate("2", Map.of("tool_name", "replan", "args", Map.of())));
        assertEquals(400, ex.getStatusCode().value());
        assertTrue(String.valueOf(ex.getReason()).contains("X-Contract-Version"));
    }

    @Test
    void gateWithContractReachesValidation() {
        // 带合法契约头 → 过门；空 tool_name 的校验路径不依赖 ApprovalService，可纯单测
        Map<String, Object> res = controller.gate("1", Map.of("tool_name", "", "args", Map.of()));
        assertEquals("ERROR", res.get("status"));
    }

    @Test
    void tokenWithoutContractHeaderIs400() {
        ResponseStatusException ex = assertThrows(ResponseStatusException.class,
                () -> controller.token(anyId, null));
        assertEquals(400, ex.getStatusCode().value());
    }
}
