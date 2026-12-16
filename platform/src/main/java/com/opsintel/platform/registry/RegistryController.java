package com.opsintel.platform.registry;

import java.util.List;
import java.util.Map;

import jakarta.servlet.http.HttpServletRequest;

import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

import com.opsintel.platform.auth.AdminGuard;

/**
 * 工具注册中心 REST 面（阶段 3 / G3）。给运维/演示用的启停入口。
 *
 * 职责：列注册表、启停工具、查当前 MCP 实际暴露面。
 * 为什么启停走 REST 而不是 MCP：启停是"管理"动作，不该暴露给模型当工具（否则模型能自己启用被禁的工具，
 *   与 Decision Gate 同理——管理权在人/运维手里）。
 * G3 断言3 演示：POST /api/registry/create_ticket/enabled {enabled:false} → engine 工具面同步消失。
 *
 * 两扇门（2026-12-17 全量上锁，wiki/13 §11）：
 *   人门 = 列注册表 / 启停 → /api/registry、/api/registry/{tool}/enabled 进拦截器名单（无令牌 401），
 *          控制器内 AdminGuard 验 role=admin（403）。
 *   机器门 = /exposed（engine 启动与每次 reload 拉当前工具面）→ 不进拦截器名单（engine 没有 JWT），
 *          控制器内验契约② X-Contract-Version=1（缺失/不对 400）。
 */
@RestController
@RequestMapping("/api/registry")
public class RegistryController {

    private final RegistryService registry;

    public RegistryController(RegistryService registry) {
        this.registry = registry;
    }

    /** 契约② 机器门校验（与 BillingController/EvalController 同款）。 */
    private void checkContract(String v) {
        if (!"1".equals(v)) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST,
                    "X-Contract-Version must be 1, got " + v);
        }
    }

    /** 列注册表元数据 + 启停状态。人门：需 admin 令牌。 */
    @GetMapping
    public ResponseEntity<?> list(HttpServletRequest request) {
        ResponseEntity<?> denied = AdminGuard.requireAdmin(request);
        if (denied != null) return denied;
        return ResponseEntity.ok(registry.list());
    }

    /** 当前 MCP 实际暴露的工具名（与注册表对照，验证"同步消失"）。机器门：需契约头。 */
    @GetMapping("/exposed")
    public List<String> exposed(
            @RequestHeader(value = "X-Contract-Version", required = false) String version) {
        checkContract(version);
        return registry.exposedTools();
    }

    /** 启停工具：body {enabled:true/false}。触发 MCP 增删 + 推送 engine reload。人门：需 admin 令牌。 */
    @PostMapping("/{toolName}/enabled")
    public ResponseEntity<?> toggle(@PathVariable("toolName") String toolName,
                                    @RequestBody Map<String, Object> body,
                                    HttpServletRequest request) {
        ResponseEntity<?> denied = AdminGuard.requireAdmin(request);
        if (denied != null) return denied;
        boolean enabled = Boolean.parseBoolean(String.valueOf(body.getOrDefault("enabled", true)));
        return ResponseEntity.ok(registry.toggle(toolName, enabled));
    }
}
