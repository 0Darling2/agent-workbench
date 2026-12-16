package com.opsintel.platform.auth;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.charset.StandardCharsets;
import java.util.Base64;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * JwtService 单测（阶段 7 加餐：手写 HS256，裁决 m09983 选型 A）。
 *
 * 为什么手写 JWT 必须有单测兜底：不引库=自己承担全部安全责任，三条经典攻击路径
 *   （alg=none 伪造 / payload 篡改 / 过期重放）必须逐条钉死——这正是 AGENTS §9
 *   "单测优先打沉默故障"的对象：验签写歪不会炸，只会"谁都放行"或"谁都拒绝"。
 * 不启 Spring 上下文：JwtService 是纯计算（密钥/有效期构造注入），new 出来直接测，秒级跑完。
 */
class JwtServiceTest {

    /** 与 application.yml dev 默认值同构的测试密钥（≥32 字节）；ObjectMapper 与 Boot 注入的同类 */
    private final JwtService jwt = new JwtService(
            "unit-test-jwt-secret-0123456789abcdef", 3600, new ObjectMapper());

    @Test
    void issueThenVerifyRoundTrip() {
        JwtService.Issued issued = jwt.issue("u_ops_alice", "alice", "user");
        JwtService.Claims c = jwt.verify(issued.token());
        assertEquals("u_ops_alice", c.userId(), "sub 必须还原成业务身份串（下游 configurable.user_id 的唯一来源）");
        assertEquals("alice", c.username());
        assertEquals("user", c.role());
        assertEquals(issued.expiresAtEpochSec(), c.expiresAtEpochSec());
        assertTrue(c.expiresAtEpochSec() > System.currentTimeMillis() / 1000, "未过期");
    }

    @Test
    void tokenHasThreeBase64UrlSegments() {
        String token = jwt.issue("u_wh_bob", "bob", "user").token();
        String[] parts = token.split("\\.");
        assertEquals(3, parts.length, "JWT 必须是 header.payload.signature 三段");
        // base64url 字符集（无 + / =），否则 URL/Header 传输会被转义搞坏
        assertTrue(token.matches("[A-Za-z0-9_-]+\\.[A-Za-z0-9_-]+\\.[A-Za-z0-9_-]+"),
                "应为无填充 base64url，实际: " + token);
    }

    @Test
    void tamperedPayloadRejected() {
        // 攻击模拟：解开 payload，把 bob 的身份改成 alice，再拼回去（签名不变）→ 必须拒
        String token = jwt.issue("u_wh_bob", "bob", "user").token();
        String[] parts = token.split("\\.");
        String forgedPayload = Base64.getUrlEncoder().withoutPadding().encodeToString(
                "{\"sub\":\"u_ops_alice\",\"usr\":\"alice\",\"role\":\"user\",\"iat\":1,\"exp\":9999999999}"
                        .getBytes(StandardCharsets.UTF_8));
        String forged = parts[0] + "." + forgedPayload + "." + parts[2];
        AuthException e = assertThrows(AuthException.class, () -> jwt.verify(forged));
        assertEquals("令牌无效或已过期", e.getMessage(), "对外话术统一，不泄露失败原因");
    }

    @Test
    void algNoneAttackRejected() {
        // 经典漏洞：header 改 {"alg":"none"} 且签名留空，赌服务端不核 alg → 必须拒
        Base64.Encoder b64 = Base64.getUrlEncoder().withoutPadding();
        String header = b64.encodeToString("{\"alg\":\"none\",\"typ\":\"JWT\"}".getBytes(StandardCharsets.UTF_8));
        String payload = b64.encodeToString(
                "{\"sub\":\"u_ops_alice\",\"usr\":\"alice\",\"role\":\"admin\",\"iat\":1,\"exp\":9999999999}"
                        .getBytes(StandardCharsets.UTF_8));
        assertThrows(AuthException.class, () -> jwt.verify(header + "." + payload + "."));
        assertThrows(AuthException.class, () -> jwt.verify(header + "." + payload + ".fakesig"));
    }

    @Test
    void wrongSecretRejected() {
        // 拿另一把密钥验同一令牌：签名对不上 → 拒（证明密钥真在起作用，不是摆设）
        String token = jwt.issue("u_ops_alice", "alice", "user").token();
        JwtService other = new JwtService("another-secret-key-0123456789abcdef", 3600, new ObjectMapper());
        assertThrows(AuthException.class, () -> other.verify(token));
    }

    @Test
    void expiredTokenRejected() {
        // ttl=-1：签发即过期（exp=now-1s）→ 必须拒（令牌是限时通行证，不是永久身份）
        JwtService shortLived = new JwtService(
                "unit-test-jwt-secret-0123456789abcdef", -1, new ObjectMapper());
        String token = shortLived.issue("u_ops_alice", "alice", "user").token();
        assertThrows(AuthException.class, () -> jwt.verify(token), "过期令牌必须拒（同一密钥，仅时间不过关）");
    }

    @Test
    void malformedTokensRejected() {
        assertThrows(AuthException.class, () -> jwt.verify(null));
        assertThrows(AuthException.class, () -> jwt.verify(""));
        assertThrows(AuthException.class, () -> jwt.verify("garbage"));
        assertThrows(AuthException.class, () -> jwt.verify("a.b.c"), "段数对但内容全坏 → 拒");
    }
}
