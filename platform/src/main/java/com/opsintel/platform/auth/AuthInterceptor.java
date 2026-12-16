package com.opsintel.platform.auth;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.servlet.HandlerInterceptor;

/**
 * JWT 认证拦截器（阶段 7 加餐：JWT 登录认证，裁决 m09983）。
 *
 * 职责：受保护端点进门先验令牌。名单由 WebConfig 维护：/api/chat、/api/docs、/api/docs/**、
 *   /api/admin/**，以及 2026-12-17 全量上锁的决策审批/台账、工具启停、故障注入端点（wiki/13 §11）：
 *   验签通过 → 把身份写进 request attribute（authUserId/authUsername/authRole），
 *   Controller 从 attribute 取 userId/username——**这就是"服务端不再信请求体身份"的落点**；
 *   验不过 → 401 JSON 直接挡回，Controller 根本不会执行。
 *
 * 为什么用 HandlerInterceptor 而不是 Filter：能拿到 Spring MVC 的路径匹配（addPathPatterns），
 *   白名单/保护名单声明式集中在 WebConfig 一处；Filter 要自己写路径判断，容易漏。
 * 为什么 attribute 传递而不是 ThreadLocal：attribute 生命周期=单次请求，随请求结束自动消失；
 *   ThreadLocal 在线程池复用下忘清理=身份串号事故（比 bug 更可怕的是"偶尔串"）。
 *
 * 全局开关 opsintel.auth.enabled=false 时直接放行（评测/调试一键回旧行为，方案第 5 条）；
 *   此时 attribute 不存在，Controller 端有"回退读 body userId"的兼容分支（见 ChatController 注释）。
 */
@Component
public class AuthInterceptor implements HandlerInterceptor {

    /** attribute 键名：Controller 侧用同名常量取（字符串对齐，改动要两处一起改） */
    public static final String ATTR_USER_ID = "authUserId";
    public static final String ATTR_USERNAME = "authUsername";
    public static final String ATTR_ROLE = "authRole";

    private final JwtService jwtService;
    /** 全局开关：true=验令牌；false=放行且不写 attribute（Controller 回退旧行为） */
    private final boolean enabled;

    public AuthInterceptor(JwtService jwtService,
                           @Value("${opsintel.auth.enabled:true}") boolean enabled) {
        this.jwtService = jwtService;
        this.enabled = enabled;
    }

    @Override
    public boolean preHandle(HttpServletRequest request, HttpServletResponse response, Object handler)
            throws IOException {
        if (!enabled) {
            return true; // 开关关=整个认证层透明，行为回到"body 自报 userId"（兜底逃生门，wiki/13 有说明）
        }
        String auth = request.getHeader("Authorization");
        if (auth == null || !auth.startsWith("Bearer ")) {
            deny(response, "缺少或格式错误的 Authorization 头（期望 Bearer <token>）");
            return false;
        }
        try {
            // verify 内部已完成 alg 核对/常数时间验签/过期检查（见 JwtService 类头三个风险点）
            JwtService.Claims c = jwtService.verify(auth.substring("Bearer ".length()).trim());
            request.setAttribute(ATTR_USER_ID, c.userId());   // 业务身份串，下游 configurable.user_id 的唯一来源
            request.setAttribute(ATTR_USERNAME, c.username()); // 登录名（日志/审计用）
            request.setAttribute(ATTR_ROLE, c.role());         // 角色：AdminGuard/UserAdminController 据此做 admin 授权
            return true;
        } catch (Exception e) {
            deny(response, "令牌无效或已过期，请重新登录");
            return false;
        }
    }

    /**
     * 401 + JSON 错误体（手写字符串即可：error 话术是固定中文，无用户输入拼接，无注入面）。
     * charset=UTF-8 必须显式：否则容器可能按 ISO-8859-1 写出，前端拿到乱码话术。
     */
    private void deny(HttpServletResponse response, String message) throws IOException {
        response.setStatus(HttpServletResponse.SC_UNAUTHORIZED);
        response.setContentType("application/json;charset=UTF-8");
        response.getWriter().write("{\"error\":\"" + message + "\"}");
    }
}
