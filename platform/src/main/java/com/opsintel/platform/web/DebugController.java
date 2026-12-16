package com.opsintel.platform.web;

import com.opsintel.platform.auth.AdminGuard;
import com.opsintel.platform.business.FaultInjector;
import io.github.resilience4j.circuitbreaker.CircuitBreaker;
import io.github.resilience4j.circuitbreaker.CircuitBreakerRegistry;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * 故障注入调试端点（阶段 4 / G4，仅开发期用）。
 *
 * <p>职责：运行时切换 FaultInjector 模式（NONE/DB_DOWN/SLOW），并回读熔断器实时状态，
 * 让 G4 故障注入演示可控、可观测、可复现（用户裁决"模拟故障开关" m03700）。
 *
 * <p>为什么单独一个 DebugController：故障注入是测试/演示设施，不属业务 API，隔离开便于阶段 7 上线前移除/鉴权。
 * 2026-12-17 全量上锁：/api/debug/** 进拦截器名单（无令牌 401）+ 两个端点 AdminGuard 验 role=admin（403）——
 * 此前任何人一条 curl 就能把业务库"注成 DB_DOWN"（DoS 面）。只读的 status 同样上锁：它暴露熔断内部状态。
 * 红线：它只改"模拟故障"开关，不碰真实数据库；熔断器状态从 CircuitBreakerRegistry 读，是 Resilience4j 的真实运行时态。
 */
@RestController
@RequestMapping("/api/debug")
public class DebugController {

    private final FaultInjector fault;
    private final CircuitBreakerRegistry registry;

    public DebugController(FaultInjector fault, CircuitBreakerRegistry registry) {
        this.fault = fault;
        this.registry = registry;
    }

    /** 切换故障模式。body: {"mode":"DB_DOWN"|"SLOW"|"NONE", "slowMs":2000}。人门：需 admin 令牌。 */
    @PostMapping("/fault")
    public ResponseEntity<?> setFault(@RequestBody Map<String, Object> body, HttpServletRequest request) {
        ResponseEntity<?> denied = AdminGuard.requireAdmin(request);
        if (denied != null) return denied;
        String modeStr = String.valueOf(body.getOrDefault("mode", "NONE"));
        FaultInjector.Mode mode;
        try {
            mode = FaultInjector.Mode.valueOf(modeStr.trim().toUpperCase());
        } catch (IllegalArgumentException e) {
            mode = FaultInjector.Mode.NONE;   // 非法值兜底为正常，避免误锁死
        }
        Long slowMs = body.get("slowMs") instanceof Number n ? n.longValue() : null;
        fault.set(mode, slowMs);
        return ResponseEntity.ok(statusBody());
    }

    /** 回读当前故障模式 + 熔断器状态/指标（演示"熔断开"的直接证据）。人门：需 admin 令牌。 */
    @GetMapping("/fault")
    public ResponseEntity<?> status(HttpServletRequest request) {
        ResponseEntity<?> denied = AdminGuard.requireAdmin(request);
        if (denied != null) return denied;
        return ResponseEntity.ok(statusBody());
    }

    /** 状态体构造（GET 回读与 POST 切换后的回执共用）。 */
    private Map<String, Object> statusBody() {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("faultMode", fault.getMode().name());
        out.put("slowMs", fault.getSlowMs());
        CircuitBreaker cb = registry.circuitBreaker("businessDb");
        out.put("circuitState", cb.getState().name());   // CLOSED / OPEN / HALF_OPEN / ...
        CircuitBreaker.Metrics m = cb.getMetrics();
        out.put("failureRate", m.getFailureRate());
        out.put("slowCallRate", m.getSlowCallRate());
        out.put("numberOfFailedCalls", m.getNumberOfFailedCalls());
        out.put("numberOfSlowCalls", m.getNumberOfSlowCalls());
        out.put("numberOfBufferedCalls", m.getNumberOfBufferedCalls());
        return out;
    }
}
