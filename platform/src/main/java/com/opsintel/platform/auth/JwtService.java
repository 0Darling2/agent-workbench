package com.opsintel.platform.auth;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Instant;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.Map;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

/**
 * 手写 HS256 JWT 签发/验签（阶段 7 加餐，裁决 m09983 选型 A）。
 *
 * 职责：登录成功后签发令牌；受保护端点验签并还原身份 claims。
 * 为什么手写而不引 jjwt/nimbus：JWT-HS256 本质=两段 base64url JSON + 一段 HMAC 签名，
 *   JDK 的 javax.crypto.Mac 全齐；引库要过依赖审批还多学一套 API，80 行手写反而把
 *   "令牌为什么防伪造"讲得明明白白（面试资产）。风险点全部显式处理：
 *   ① 验签时强制 alg=HS256——否则攻击者把 header 改成 {"alg":"none"} 就能免签伪造（经典漏洞）；
 *   ② 签名比较用 MessageDigest.isEqual 常数时间——防时序侧信道；
 *   ③ exp 过期即拒——令牌是"限时通行证"，不是永久身份。
 *
 * claims 设计（最小集）：sub=业务身份串(u_ops_alice)、usr=登录名(alice)、role=角色、
 *   iat=签发时间、exp=过期时间（epoch 秒）。**不放任何敏感信息**：JWT payload 只是
 *   base64url 编码不是加密，谁都能解开看。
 *
 * 入参：issue(userId,username,role) / verify(token)；出参见方法注释。
 * 线程安全：无可变状态（Mac 每次现取，ObjectMapper 线程安全），单例 @Service 可用。
 */
@Service
public class JwtService {

    /** 固定 header：alg 写死 HS256；verify 端会强制核对，杜绝 alg 混淆攻击 */
    private static final String HEADER_JSON = "{\"alg\":\"HS256\",\"typ\":\"JWT\"}";

    /** 签名密钥：生产走 env OPSINTEL_AUTH_SECRET；dev 有默认值（同 approval.secret 模式，application.yml 注释） */
    private final byte[] secret;
    /** 令牌有效期（秒）：12 小时=一个工作日，下班自动失效；改小调大都在 yml */
    private final long ttlSeconds;
    /** JSON 序列化：复用 Boot 容器里的单例（配置一致，不另建） */
    private final ObjectMapper mapper;

    public JwtService(@Value("${opsintel.auth.secret}") String secret,
                      @Value("${opsintel.auth.ttl-seconds:43200}") long ttlSeconds,
                      ObjectMapper mapper) {
        // 密钥直接取 UTF-8 字节：HS256 建议密钥≥32字节，dev 默认值与生产注入值都满足（见 yml）
        this.secret = secret.getBytes(StandardCharsets.UTF_8);
        this.ttlSeconds = ttlSeconds;
        this.mapper = mapper;
    }

    /**
     * 验签成功还原出的身份（不可变记录）。
     *
     * @param userId            业务身份串，如 u_ops_alice——**下游 configurable.user_id 只认它**
     * @param username          登录名，如 alice（展示/日志用）
     * @param role              角色（user/admin，本期仅记录不鉴权，二期管理端用）
     * @param expiresAtEpochSec 过期时刻（epoch 秒），前端据此提前刷新/提示
     */
    public record Claims(String userId, String username, String role, long expiresAtEpochSec) {}

    /**
     * 签发结果：令牌串 + 过期时刻（Controller 一次拿齐，不用再解一遍令牌）。
     */
    public record Issued(String token, long expiresAtEpochSec) {}

    /**
     * 签发令牌。
     *
     * @param userId   业务身份串（来自 app_user.user_id，登录时已查库核实）
     * @param username 登录名
     * @param role     角色
     * @return Issued(token, expiresAtEpochSec)
     * 为什么 iat/exp 用 epoch 秒不用毫秒：JWT 标准（RFC 7519 NumericDate）定义为秒。
     */
    public Issued issue(String userId, String username, String role) {
        long now = Instant.now().getEpochSecond();
        long exp = now + ttlSeconds;
        // LinkedHashMap 保证序列化后字段顺序稳定（sub/usr/role/iat/exp），调试肉眼可 diff
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("sub", userId);
        payload.put("usr", username);
        payload.put("role", role);
        payload.put("iat", now);
        payload.put("exp", exp);
        try {
            Base64.Encoder b64url = Base64.getUrlEncoder().withoutPadding(); // JWT 用无填充 base64url（RFC 7515）
            String head = b64url.encodeToString(HEADER_JSON.getBytes(StandardCharsets.UTF_8));
            String body = b64url.encodeToString(mapper.writeValueAsBytes(payload));
            String signingInput = head + "." + body;
            String sig = b64url.encodeToString(hmacSha256(signingInput.getBytes(StandardCharsets.UTF_8)));
            return new Issued(signingInput + "." + sig, exp);
        } catch (Exception e) {
            // 走到这里=密钥/序列化环境异常，必须炸（fail-loud），不能发残令牌
            throw new IllegalStateException("JWT 签发失败", e);
        }
    }

    /**
     * 验签并还原身份。
     *
     * @param token 完整 JWT 串（header.payload.signature）
     * @return Claims（userId/username/role/exp）
     * @throws AuthException 任何不过关的情况统一抛它（格式错/alg 不对/签名不符/过期），
     *                       对外话术收敛为"令牌无效或已过期"——不给攻击者反馈哪一步没过。
     */
    @SuppressWarnings("unchecked")
    public Claims verify(String token) {
        if (token == null || token.isBlank()) {
            throw new AuthException("令牌无效或已过期");
        }
        String[] parts = token.split("\\.", -1); // -1 保留尾段空串，"a.b." 也算 3 段进而验签失败
        if (parts.length != 3) {
            throw new AuthException("令牌无效或已过期");
        }
        try {
            // ① 先核 header.alg：只认 HS256，堵死 {"alg":"none"} 免签伪造
            Map<String, Object> header = mapper.readValue(
                    Base64.getUrlDecoder().decode(parts[0]), Map.class);
            if (!"HS256".equals(header.get("alg"))) {
                throw new AuthException("令牌无效或已过期");
            }
            // ② 重算签名并常数时间比较（isEqual 不短路，防时序侧信道）
            byte[] expectedSig = hmacSha256((parts[0] + "." + parts[1]).getBytes(StandardCharsets.UTF_8));
            byte[] actualSig = Base64.getUrlDecoder().decode(parts[2]);
            if (!MessageDigest.isEqual(expectedSig, actualSig)) {
                throw new AuthException("令牌无效或已过期");
            }
            // ③ 签名对了才信 payload（顺序不能反：先读内容再验签=把伪造数据当真相）
            Map<String, Object> payload = mapper.readValue(
                    Base64.getUrlDecoder().decode(parts[1]), Map.class);
            long exp = ((Number) payload.get("exp")).longValue();
            if (exp < Instant.now().getEpochSecond()) {
                throw new AuthException("令牌无效或已过期");
            }
            return new Claims((String) payload.get("sub"), (String) payload.get("usr"),
                    (String) payload.get("role"), exp);
        } catch (AuthException e) {
            throw e; // 业务拒绝原样上抛
        } catch (Exception e) {
            // base64/JSON/字段缺失等一切解析异常 → 同一话术（坏令牌与伪造令牌对外无区别）
            throw new AuthException("令牌无效或已过期");
        }
    }

    /**
     * HMAC-SHA256 签名（每次现取 Mac 实例：Mac 非线程安全，共享实例在并发下会算出脏签名）。
     */
    private byte[] hmacSha256(byte[] data) throws Exception {
        Mac mac = Mac.getInstance("HmacSHA256");
        mac.init(new SecretKeySpec(secret, "HmacSHA256"));
        return mac.doFinal(data);
    }
}
