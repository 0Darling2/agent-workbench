package com.opsintel.platform.auth;

import java.util.Map;

import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import jakarta.servlet.http.HttpServletRequest;

/**
 * 认证端点（阶段 7 加餐：JWT 登录认证，裁决 m09983）。
 *
 * 职责：POST /api/auth/login 换令牌；GET /api/auth/me 用令牌问"我是谁"。
 * 为什么这两个端点自身不进拦截器保护名单（WebConfig 只保护 /api/chat 与 /api/docs*）：
 *   login 是"领证窗口"，保护它=没证领不到证，死锁；me 是前端启动时自检令牌用的，
 *   自己解析 Bearer 头（复用 JwtService.verify），坏令牌 401，语义等价于被保护。
 * /me 的价值：portal 刷新页面时 localStorage 里的 token 可能已过期/被改，
 *   先问 me 再决定进工作台还是回登录页——避免"进了页面每个请求都 401"的烂体验。
 *
 * 入参/出参见各方法；失败统一 401 + {"error":"中文话术"}（与拦截器同构，前端只需认 error 字段）。
 * 限流（P4，裁决 m11641）：login 按客户端 IP 固定窗口 5 次/分钟——演示账号是故意公开的弱密码
 *   （裁决 m09983），无限流=任何人可无成本爆破；超额 429 + Retry-After（诚实报忙，不静默丢弃）。
 *   为什么用 getRemoteAddr 而不解析 X-Forwarded-For：本项目无反代（单副本直连），
 *   信任伪造头反而给爆破者换 key 的后门；真上反代时这里要跟着改（wiki/14 如实记录）。
 */
@RestController
@RequestMapping("/api/auth")
public class AuthController {

    /** 登录限流：每 IP 每分钟 5 次。为什么 5：正常人输错三次就停了，5 留了余量又让脚本爆破无利可图。 */
    static final int LOGIN_LIMIT_PER_MINUTE = 5;

    private final AuthService authService;
    private final JwtService jwtService;
    private final RateLimiter rateLimiter;

    public AuthController(AuthService authService, JwtService jwtService, RateLimiter rateLimiter) {
        this.authService = authService;
        this.jwtService = jwtService;
        this.rateLimiter = rateLimiter;
    }

    /**
     * 登录请求体（字段名与 portal/评测脚本对齐：{"username":"alice","password":"alice123"}）。
     */
    public record LoginRequest(String username, String password) {}

    /**
     * 登录：口令正确 → 200 {token,userId,username,role,expiresAt}；否则 401 {error}；
     *   超频 → 429 {error} + Retry-After 头（限流在口令校验之前——被限的请求连 PBKDF2 都不跑，
     *   爆破的成本转嫁给攻击者的等待，而不是我方的 21 万轮哈希 CPU）。
     * 为什么把口令错误映射 401 而不是 400：401 语义="你是谁我不认"，前端拦截 401 统一回登录页。
     */
    @PostMapping("/login")
    public ResponseEntity<Map<String, Object>> login(@RequestBody LoginRequest req,
                                                     HttpServletRequest servletRequest) {
        String ip = servletRequest.getRemoteAddr();
        if (!rateLimiter.tryAcquire("login:" + ip, LOGIN_LIMIT_PER_MINUTE)) {
            long retryAfter = rateLimiter.secondsUntilReset();
            return ResponseEntity.status(429)
                    .header("Retry-After", String.valueOf(retryAfter))
                    .body(Map.of("error", "登录尝试过于频繁（每 IP 每分钟最多 " + LOGIN_LIMIT_PER_MINUTE
                            + " 次），请 " + retryAfter + " 秒后再试"));
        }
        try {
            AuthService.LoginResult r = authService.login(req.username(), req.password());
            return ResponseEntity.ok(Map.of(
                    "token", r.token(),
                    "userId", r.userId(),
                    "username", r.username(),
                    "role", r.role(),
                    "expiresAt", r.expiresAt()));
        } catch (AuthException e) {
            return ResponseEntity.status(401).body(Map.of("error", e.getMessage()));
        }
    }

    /**
     * 令牌自检：Bearer 有效 → 200 身份信息；缺失/无效/过期 → 401 {error}。
     * 为什么 catch Exception 兜底：verify 对 AuthException 之外的解析异常已内部收敛，
     *   这里再兜一层是防"header 取值 NPE"之类的边缘炸出 500（认证端点永远只吐 200/401）。
     */
    @GetMapping("/me")
    public ResponseEntity<Map<String, Object>> me(
            @RequestHeader(value = "Authorization", required = false) String auth) {
        try {
            if (auth == null || !auth.startsWith("Bearer ")) {
                return ResponseEntity.status(401)
                        .body(Map.of("error", "缺少 Authorization: Bearer <token>"));
            }
            JwtService.Claims c = jwtService.verify(auth.substring("Bearer ".length()).trim());
            return ResponseEntity.ok(Map.of(
                    "userId", c.userId(),
                    "username", c.username(),
                    "role", c.role(),
                    "expiresAt", c.expiresAtEpochSec()));
        } catch (Exception e) {
            return ResponseEntity.status(401).body(Map.of("error", "令牌无效或已过期"));
        }
    }
}
