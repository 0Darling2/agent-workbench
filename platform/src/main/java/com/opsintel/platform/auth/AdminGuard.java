package com.opsintel.platform.auth;

import jakarta.servlet.http.HttpServletRequest;
import java.util.Map;
import org.springframework.http.ResponseEntity;

/**
 * admin 角色授权闸门（2026-12-17 全量上锁引入，跨控制器复用）。
 *
 * <p>职责：把人门端点（决策审批/台账、工具启停、故障注入）的"第二级验收"抽到一处——
 * 拦截器已做第一级认证（{@link AuthInterceptor}，无/坏令牌 401，role 写进 request attribute），
 * 这里再验 role 必须 = admin，否则 403。两级分工与 {@code UserAdminController} 同款：
 * 认证管"你是谁"，授权管"你能不能干这个"。
 *
 * <p>为什么独立成类：三个控制器都要同一道闸，复制三份 requireAdmin 迟早出现话术/逻辑漂移；
 * 放 {@code auth} 包与 AuthInterceptor 成对，安全语义集中在一处。
 *
 * <p>为什么 {@code opsintel.auth.enabled=false}（全局应急阀）时这里恒 403：
 * 拦截器放行不写 attribute → role 判不过 → 拒绝。破坏性操作宁可应急模式下不可用，
 * 也不开"免令牌审批/停服/注故障"的后门——与 UserAdminController 同纪律。
 */
public final class AdminGuard {

    private AdminGuard() {
    }

    /**
     * 授权闸门：attribute 里的 role 必须 = admin。
     *
     * @return null=放行（调用方判空）；否则 403 + {"error":"..."}（与拦截器 401 同构，前端统一读 error 字段）
     */
    public static ResponseEntity<?> requireAdmin(HttpServletRequest request) {
        if (!"admin".equals(request.getAttribute(AuthInterceptor.ATTR_ROLE))) {
            return ResponseEntity.status(403)
                    .body(Map.of("error", "需要 admin 角色（请先用 admin 账号登录管理端）"));
        }
        return null;
    }
}
