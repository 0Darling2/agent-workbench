package com.opsintel.platform.web;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;

import java.util.Map;

import org.junit.jupiter.api.Test;
import org.springframework.http.ResponseEntity;
import org.springframework.mock.web.MockHttpServletRequest;

import com.opsintel.platform.auth.AuthInterceptor;

/**
 * DebugController 上锁单测（2026-12-17 全量上锁）。
 * GET+POST /api/debug/fault 均需 admin：无/非 admin 角色 403，
 * 且守卫必须先于 FaultInjector/CircuitBreakerRegistry 使用（构造传 null 依赖验证）。
 */
class DebugControllerGuardTest {

    private final DebugController controller = new DebugController(null, null);

    @Test
    void statusWithoutAdminIs403() {
        ResponseEntity<?> r = controller.status(new MockHttpServletRequest());
        assertNotNull(r);
        assertEquals(403, r.getStatusCode().value());
    }

    @Test
    void statusWithUserRoleIs403() {
        MockHttpServletRequest req = new MockHttpServletRequest();
        req.setAttribute(AuthInterceptor.ATTR_ROLE, "user");
        assertEquals(403, controller.status(req).getStatusCode().value());
    }

    @Test
    void setFaultWithoutAdminIs403() {
        ResponseEntity<?> r = controller.setFault(Map.of("mode", "DB_DOWN"),
                new MockHttpServletRequest());
        assertNotNull(r);
        assertEquals(403, r.getStatusCode().value());
    }

    @Test
    void setFaultWithUserRoleIs403() {
        MockHttpServletRequest req = new MockHttpServletRequest();
        req.setAttribute(AuthInterceptor.ATTR_ROLE, "user");
        assertEquals(403,
                controller.setFault(Map.of("mode", "DB_DOWN"), req).getStatusCode().value());
    }
}
