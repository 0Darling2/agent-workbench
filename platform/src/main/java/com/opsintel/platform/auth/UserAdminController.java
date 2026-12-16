package com.opsintel.platform.auth;

import java.util.List;
import java.util.Map;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.http.ResponseEntity;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import jakarta.servlet.http.HttpServletRequest;

/**
 * 用户管理端点（阶段 7 加餐：管理端「用户管理」页，裁决 m10281）。
 *
 * 职责：admin 建账号 / 停用 / 恢复 / 列账号。为什么需要：V9 种子只有 4 个演示账号，
 *   隔离机制本身不限人数（user_id 是任意字符串），缺的只是"开户"入口——本控制器补上。
 *
 * 鉴权模型（与其他 /api/** 不同，这是本项目第一批**验角色**的端点）：
 *   ① WebConfig 把 /api/admin/** 加进 AuthInterceptor 名单 → 无令牌/坏令牌 401 挡在门外；
 *   ② 进门后本控制器再验 attribute 里的 role 必须 = admin，否则 403——
 *      两级分开的原因：拦截器只管"你是谁"（认证），"你能不能干这个"（授权）是业务规则，
 *      写在控制器里才能带上中文话术与具体端点语义。
 *   ③ opsintel.auth.enabled=false（全局应急阀）时 attribute 不存在 → 这里恒 403：
 *      **用户管理是破坏性操作，宁可应急模式下不可用，也不开"免令牌建账号"的后门**。
 *
 * 停用为什么是软开关（V10 disabled 列）而不是 DELETE：账号牵扯 checkpoint/文档 owner/
 *   工单/计费流水等历史数据，物理删人会让历史指向"查无此人"；停用=登录被拒但历史完好、可逆。
 *
 * 分层说明（AGENTS §6）：Service 内嵌 JdbcTemplate 兼 DAO 的项目纪律同样适用于本控制器
 *   （三条 SQL 不值得单开 Service 层，与 DecisionController 同款取舍）。
 */
@RestController
@RequestMapping("/api/admin/users")
public class UserAdminController {

    private final JdbcTemplate jdbc;

    public UserAdminController(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    /** 建账号请求体（role 只收 user/admin 两值，其余 400——角色是安全边界，不接受自由文本入库）。 */
    public record CreateUserRequest(String username, String userId, String password, String role) {}

    /** 停用/恢复请求体：{"disabled":true|false}。 */
    public record SetDisabledRequest(boolean disabled) {}

    /**
     * 列账号。SELECT 显式列名——**永不带 password_hash**（哈希不出服务端，
     * 即使是 admin 页面；泄露哈希=给离线爆破发原料）。
     */
    @GetMapping
    public ResponseEntity<?> list(HttpServletRequest request) {
        ResponseEntity<?> denied = requireAdmin(request);
        if (denied != null) return denied;
        List<Map<String, Object>> rows = jdbc.queryForList(
                "SELECT username, user_id, role, disabled, created_at FROM app_user ORDER BY created_at, username");
        return ResponseEntity.ok(rows);
    }

    /**
     * 建账号：服务端生成 PBKDF2 哈希（PasswordUtil.hash，21 万轮+随机盐）——
     * 前端永远只发明文口令走本机 HTTP，哈希从不过网络。
     * 重名/重 user_id 由数据库 UNIQUE 约束兜底（catch DuplicateKeyException → 409），
     * 不在应用层先查后插：查-插之间有并发窗口，靠约束才是唯一可靠的。
     */
    @PostMapping
    public ResponseEntity<?> create(@RequestBody CreateUserRequest req, HttpServletRequest request) {
        ResponseEntity<?> denied = requireAdmin(request);
        if (denied != null) return denied;
        // 入参校验先于任何 SQL：空名/短密码直接 400，带中文话术（比数据库约束报错可读）
        if (req.username() == null || req.username().isBlank()) return bad("username 不能为空");
        if (req.userId() == null || req.userId().isBlank()) return bad("userId（业务身份串）不能为空");
        if (req.password() == null || req.password().length() < 6) return bad("密码至少 6 位");
        String role = (req.role() == null || req.role().isBlank()) ? "user" : req.role();
        if (!role.equals("user") && !role.equals("admin")) return bad("role 只能是 user 或 admin");
        try {
            jdbc.update("INSERT INTO app_user (username, user_id, password_hash, role) VALUES (?,?,?,?)",
                    req.username().trim(), req.userId().trim(), PasswordUtil.hash(req.password()), role);
        } catch (DuplicateKeyException e) {
            // username 是主键、user_id 是 UNIQUE，两者任一撞了都走这里；话术不区分是哪个撞了
            // （与登录防枚举同纪律），admin 看列表就知道撞了谁
            return ResponseEntity.status(409).body(Map.of("error", "用户名或业务身份串已存在"));
        }
        return ResponseEntity.ok(Map.of(
                "username", req.username().trim(), "userId", req.userId().trim(), "role", role));
    }

    /**
     * 停用/恢复账号：UPDATE disabled 位。
     * 防自锁：不允许停用**自己当前登录的账号**（username 取自验签 attribute，不信 body）——
     * 停用即时生效（下次登录被拒），admin 把自己停了就只能改库捞回来，演示现场是事故。
     * 已签发的令牌在过期前仍然有效（无吊销机制，wiki/13 §2 如实记录的边界）：
     * 停用挡的是"再登录"，不是"在线会话"；要立刻踢人需等 ttl（12h）或重启换密钥。
     */
    @PostMapping("/{username}/disabled")
    public ResponseEntity<?> setDisabled(@PathVariable String username,
                                         @RequestBody SetDisabledRequest req,
                                         HttpServletRequest request) {
        ResponseEntity<?> denied = requireAdmin(request);
        if (denied != null) return denied;
        Object me = request.getAttribute(AuthInterceptor.ATTR_USERNAME);
        if (req.disabled() && username.equals(me)) {
            return bad("不能停用当前登录的自己（防自锁）；要停用请先换另一个 admin 账号登录");
        }
        int updated = jdbc.update("UPDATE app_user SET disabled = ? WHERE username = ?", req.disabled(), username);
        if (updated == 0) {
            return ResponseEntity.status(404).body(Map.of("error", "账号不存在: " + username));
        }
        return ResponseEntity.ok(Map.of("username", username, "disabled", req.disabled()));
    }

    /** 授权闸门：attribute 里的 role 必须 = admin（拦截器验签后写入，见类头鉴权模型②③）。 */
    private ResponseEntity<?> requireAdmin(HttpServletRequest request) {
        if (!"admin".equals(request.getAttribute(AuthInterceptor.ATTR_ROLE))) {
            return ResponseEntity.status(403)
                    .body(Map.of("error", "需要 admin 角色（用户管理页请先用 admin 账号登录）"));
        }
        return null; // null=放行（调用方判空，比抛异常控制流更直白）
    }

    /** 400 + 中文话术（与 401/403 同构 {"error":...}，前端 j() 统一读 error 字段）。 */
    private ResponseEntity<?> bad(String message) {
        return ResponseEntity.badRequest().body(Map.of("error", message));
    }
}
