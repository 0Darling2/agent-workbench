package com.opsintel.platform.auth;

import java.util.Map;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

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
 */
@RestController
@RequestMapping("/api/auth")
public class AuthController {

    private final AuthService authService;
    private final JwtService jwtService;

    public AuthController(AuthService authService, JwtService jwtService) {
        this.authService = authService;
        this.jwtService = jwtService;
    }

    /**
     * 登录请求体（字段名与 portal/评测脚本对齐：{"username":"alice","password":"alice123"}）。
     */
    public record LoginRequest(String username, String password) {}

    /**
     * 登录：口令正确 → 200 {token,userId,username,role,expiresAt}；否则 401 {error}。
     * 为什么把口令错误映射 401 而不是 400：401 语义="你是谁我不认"，前端拦截 401 统一回登录页。
     */
    @PostMapping("/login")
    public ResponseEntity<Map<String, Object>> login(@RequestBody LoginRequest req) {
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
