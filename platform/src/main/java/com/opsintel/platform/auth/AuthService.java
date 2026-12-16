package com.opsintel.platform.auth;

import java.util.List;
import java.util.Map;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

/**
 * 登录业务（阶段 7 加餐：JWT 登录认证，裁决 m09983）。
 *
 * 职责：查 app_user 核口令 → 委托 JwtService 签发令牌。
 * 分层说明（AGENTS §6）：本项目 Service 内嵌 JdbcTemplate 兼 DAO，无独立 Mapper——
 *   认证只有一条按主键查用户的 SQL，为它单开 DAO 层是过度设计。
 * 为什么查 platform 库：身份/用户数据归属 platform（红线 AGENTS §3），engine 永远见不到口令哈希。
 *
 * 入参：login(username, password)；出参：LoginResult（见记录定义）。
 * 失败语义：用户不存在、口令错、参数空——**全部抛同一话术 AuthException("用户名或密码错误")**，
 *   不告诉调用方"用户名存在但密码错"（防用户名枚举探测）。
 */
@Service
public class AuthService {

    private final JdbcTemplate jdbc;
    private final JwtService jwt;

    public AuthService(JdbcTemplate jdbc, JwtService jwt) {
        this.jdbc = jdbc;
        this.jwt = jwt;
    }

    /**
     * 登录成功的一次性返回包（Controller 直接序列化成响应体）。
     *
     * @param token     JWT 串（前端存 localStorage，后续请求放 Authorization: Bearer）
     * @param userId    业务身份串（u_ops_alice）——前端展示用；**服务端取值永远走验签，不信前端回传**
     * @param username  登录名（alice）
     * @param role      角色（user/admin）
     * @param expiresAt 过期时刻（epoch 秒）
     */
    public record LoginResult(String token, String userId, String username, String role, long expiresAt) {}

    /**
     * 用户名+口令 → 令牌。
     *
     * @param username 登录名（app_user 主键）
     * @param password 明文口令（HTTPS 之外不落任何日志）
     * @return LoginResult
     * @throws AuthException 一切认证失败（统一话术，见类头）
     */
    public LoginResult login(String username, String password) {
        if (username == null || username.isBlank() || password == null || password.isEmpty()) {
            throw new AuthException("用户名或密码错误"); // 空参也走同一话术，不开"参数校验"旁路信息
        }
        List<Map<String, Object>> rows = jdbc.queryForList(
                "SELECT user_id, password_hash, role, disabled FROM app_user WHERE username = ?", username);
        if (rows.isEmpty()) {
            throw new AuthException("用户名或密码错误");
        }
        Map<String, Object> row = rows.get(0);
        // 停用账号拒绝登录（管理端「用户管理」页可停用/恢复，裁决 m10281）。
        // 为什么话术与"密码错误"同款：停用状态不对外暴露（防账号枚举探测），
        //   管理员知道谁被停用；停用发生在验签之前，被停账号连"密码对不对"都探测不到。
        if (Boolean.TRUE.equals(row.get("disabled"))) {
            throw new AuthException("用户名或密码错误");
        }
        String storedHash = (String) row.get("password_hash");
        // verify 内含 21 万轮 PBKDF2（约 0.1s）：慢是特性不是 bug——在线爆破被拖到不可行
        if (!PasswordUtil.verify(password, storedHash)) {
            throw new AuthException("用户名或密码错误");
        }
        String userId = (String) row.get("user_id");
        String role = (String) row.get("role");
        JwtService.Issued issued = jwt.issue(userId, username, role);
        return new LoginResult(issued.token(), userId, username, role, issued.expiresAtEpochSec());
    }
}
