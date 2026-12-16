package com.opsintel.platform.registry;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;

import java.util.Map;

import org.junit.jupiter.api.Test;
import org.springframework.http.ResponseEntity;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.web.server.ResponseStatusException;

import com.opsintel.platform.auth.AuthInterceptor;

/**
 * RegistryController 两扇门单测（2026-12-17 全量上锁）。
 * 人门（列注册表/启停）：无 admin 角色 → 403（null RegistryService 保证守卫先于依赖）。
 * 机器门（/exposed）：缺/错契约头 → 400。
 */
class RegistryControllerGuardTest {

    private final RegistryController controller = new RegistryController(null);

    @Test
    void listWithoutAdminIs403() {
        ResponseEntity<?> r = controller.list(new MockHttpServletRequest());
        assertNotNull(r);
        assertEquals(403, r.getStatusCode().value());
    }

    @Test
    void listWithUserRoleIs403() {
        MockHttpServletRequest req = new MockHttpServletRequest();
        req.setAttribute(AuthInterceptor.ATTR_ROLE, "user");
        assertEquals(403, controller.list(req).getStatusCode().value());
    }

    @Test
    void toggleWithoutAdminIs403() {
        ResponseEntity<?> r = controller.toggle("create_ticket", Map.of("enabled", false),
                new MockHttpServletRequest());
        assertNotNull(r);
        assertEquals(403, r.getStatusCode().value());
    }

    @Test
    void exposedWithoutContractHeaderIs400() {
        ResponseStatusException ex = assertThrows(ResponseStatusException.class,
                () -> controller.exposed(null));
        assertEquals(400, ex.getStatusCode().value());
    }

    @Test
    void exposedWithWrongContractVersionIs400() {
        ResponseStatusException ex = assertThrows(ResponseStatusException.class,
                () -> controller.exposed("0"));
        assertEquals(400, ex.getStatusCode().value());
    }
}
