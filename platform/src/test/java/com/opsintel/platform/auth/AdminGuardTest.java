package com.opsintel.platform.auth;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;

import java.util.Map;

import org.junit.jupiter.api.Test;
import org.springframework.http.ResponseEntity;
import org.springframework.mock.web.MockHttpServletRequest;

/**
 * AdminGuard 单测（2026-12-17 全量上锁）。
 * 打的是"第二级验收"：拦截器只认证不授权，role=user 的合法令牌必须被 403 挡在人门外；
 * 应急阀关闭认证（attribute 不存在）时也必须 fail-closed 403，不能变成"免令牌审批"后门。
 */
class AdminGuardTest {

    @Test
    void missingRoleAttributeIsRejected() {
        // 模拟 opsintel.auth.enabled=false 或未经拦截器：放行不写 attribute → 必须 403
        ResponseEntity<?> r = AdminGuard.requireAdmin(new MockHttpServletRequest());
        assertNotNull(r);
        assertEquals(403, r.getStatusCode().value());
    }

    @Test
    void userRoleIsRejected() {
        MockHttpServletRequest req = new MockHttpServletRequest();
        req.setAttribute(AuthInterceptor.ATTR_ROLE, "user");
        ResponseEntity<?> r = AdminGuard.requireAdmin(req);
        assertNotNull(r);
        assertEquals(403, r.getStatusCode().value());
        @SuppressWarnings("unchecked")
        Map<String, Object> body = (Map<String, Object>) r.getBody();
        assertNotNull(body.get("error"), "403 体必须带 error 字段（前端统一读 error）");
    }

    @Test
    void adminRolePasses() {
        MockHttpServletRequest req = new MockHttpServletRequest();
        req.setAttribute(AuthInterceptor.ATTR_ROLE, "admin");
        assertNull(AdminGuard.requireAdmin(req), "admin 角色应放行（返回 null）");
    }
}
