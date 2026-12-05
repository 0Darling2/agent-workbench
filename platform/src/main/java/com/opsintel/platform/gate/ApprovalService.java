package com.opsintel.platform.gate;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Instant;
import java.util.Base64;
import java.util.Map;
import java.util.TreeMap;
import java.util.UUID;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import com.fasterxml.jackson.databind.ObjectMapper;

/**
 * 审批通行证服务（阶段 3 / G3，Decision Gate 的 L2 核心）。
 *
 * 职责：把"人工批准"变成一张可验证的一次性 HMAC 通行证，并在工具执行前验签核销。
 * 为什么 HMAC 而不是 JWT（用户裁决 m02211）：只需"防伪造+防篡改+防重放"三件事，
 *   HmacSHA256 自签 80 行搞定，不引 JWT 库、不引 security 全家桶；JWT 的 header/alg/claims
 *   结构对本场景是冗余。面试可讲"参数绑定 + 一次性核销"两个安全点。
 *
 * 通行证格式：base64url(payload) + "." + base64url(HMAC-SHA256(payload, secret))
 *   payload = decisionId|toolName|argsDigest|expEpochSeconds
 *   三重绑定：decisionId（nonce，全局唯一防重放）+ toolName（防挪用到别的工具）
 *            + argsDigest（防参数篡改：改一个字段摘要就对不上）。
 *
 * 数据归属红线：台账只落 platform 库；engine 永远拿不到 secret，只能拿签发好的 token。
 */
@Service
public class ApprovalService {

    private final JdbcTemplate jdbc;
    private final ObjectMapper mapper = new ObjectMapper();
    private final String secret;
    private final long ttlSeconds;

    public ApprovalService(JdbcTemplate jdbc,
                           @Value("${opsintel.approval.secret}") String secret,
                           @Value("${opsintel.approval.ttl-seconds:600}") long ttlSeconds) {
        this.jdbc = jdbc;
        this.secret = secret;
        this.ttlSeconds = ttlSeconds;
    }

    /** 规范化参数摘要：TreeMap 按 key 排序 + 紧凑 JSON + SHA-256。
     *  为什么排序：保证 {a,b} 与 {b,a} 摘要一致（参数顺序不该影响绑定）；
     *  为什么紧凑：去掉空格歧义，同一组参数永远算出同一摘要。 */
    public String computeArgsDigest(Map<String, Object> args) {
        try {
            String canonical = mapper.writeValueAsString(new TreeMap<>(args));
            MessageDigest sha = MessageDigest.getInstance("SHA-256");
            return hex(sha.digest(canonical.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception e) {
            throw new IllegalStateException("参数摘要计算失败", e);
        }
    }

    /** 申请审批（工具无 token 调用时触发）：落一条 pending 台账，返回 decision_id 供人工审批。
     *  这一步不执行任何业务写操作——只是"登记一个待批请求"。 */
    @Transactional
    public Map<String, Object> requestApproval(String toolName, Map<String, Object> args, String requestedBy) {
        UUID decisionId = UUID.randomUUID();
        String digest = computeArgsDigest(args);
        try {
            jdbc.update("INSERT INTO decision_ledger(decision_id, level, tool_name, args_digest, payload,"
                            + " requested_by, status) VALUES (?, 'L2', ?, ?, ?::jsonb, ?, 'pending')",
                    decisionId, toolName, digest, mapper.writeValueAsString(args), requestedBy);
        } catch (Exception e) {
            throw new IllegalStateException("审批登记失败", e);
        }
        return Map.of("status", "APPROVAL_REQUIRED", "decision_id", decisionId.toString(),
                "message", "L2 写操作需人工批准：请审批人 POST /api/decisions/" + decisionId
                        + "/approve，批准后带 decision_id 重试。");
    }

    /** 人工批准：pending → approved，同时签发 HMAC 通行证（同一事务，要么都成要么都不成）。
     *  为什么批准即签发：审批与发证原子化，避免"批了但没证"的中间态被钻空子。 */
    @Transactional
    public void approve(UUID decisionId, String decidedBy) {
        var rows = jdbc.queryForList(
                "SELECT tool_name, args_digest, status FROM decision_ledger WHERE decision_id=?", decisionId);
        if (rows.isEmpty()) {
            throw new IllegalArgumentException("审批单不存在: " + decisionId);
        }
        var row = rows.get(0);
        if (!"pending".equals(row.get("status"))) {
            throw new IllegalStateException("审批单状态非 pending，不可重复批准: " + row.get("status"));
        }
        long exp = Instant.now().getEpochSecond() + ttlSeconds;
        String payload = decisionId + "|" + row.get("tool_name") + "|" + row.get("args_digest") + "|" + exp;
        String token = base64Url(payload.getBytes(StandardCharsets.UTF_8)) + "." + base64Url(hmac(payload));
        // 条件 UPDATE（原子 compare-and-set）：只有仍是 pending 才批准成功（同类 check-then-act 竞态）。
        // 为什么：上面 SELECT 判 pending 后到 UPDATE 之间，另一个并发 approve 可能已批准/拒绝；
        //   把状态判定压进 WHERE，rows=0 说明已被处理，拒绝重复批准（避免双签发通行证）。
        int approved = jdbc.update(
                "UPDATE decision_ledger SET status='approved', decided_by=?, decided_at=now(),"
                        + " token=?, token_expires_at=to_timestamp(?)"
                        + " WHERE decision_id=? AND status='pending'",
                decidedBy, token, exp, decisionId);
        if (approved != 1) {
            throw new IllegalStateException("审批单已被处理（并发批准/状态变更），不可重复批准");
        }
    }

    /** 取回通行证（engine 带 decision_id 重试时调）：仅 approved 且未核销且未过期才返回。
     *  为什么单独一个取回端点：让 token 不经过模型上下文（engine 后端取，模型只见 decision_id）。 */
    public String getToken(UUID decisionId) {
        var rows = jdbc.queryForList(
                "SELECT token, status, used_at, token_expires_at FROM decision_ledger WHERE decision_id=?",
                decisionId);
        if (rows.isEmpty()) {
            throw new IllegalArgumentException("审批单不存在: " + decisionId);
        }
        var row = rows.get(0);
        if (!"approved".equals(row.get("status")) || row.get("used_at") != null) {
            throw new IllegalStateException("审批单未批准或已核销，无可用通行证");
        }
        Instant exp = ((java.sql.Timestamp) row.get("token_expires_at")).toInstant();
        if (Instant.now().isAfter(exp)) {
            throw new IllegalStateException("通行证已过期");
        }
        return (String) row.get("token");
    }

    /** 验签 + 核销（工具执行前的最后一道闸）：任何一关不过即抛异常拒绝执行。
     *  顺序：格式 → HMAC 防伪 → 过期 → 台账状态/一次性 → 工具名绑定 → 参数摘要绑定 → 核销。
     *  为什么核销放最后：前面全过了才标记 used，避免"验失败却把证烧了"。 */
    @Transactional
    public void verifyAndConsume(String token, String toolName, String argsDigest) {
        if (token == null || !token.contains(".")) {
            throw new SecurityException("通行证格式非法");
        }
        String[] parts = token.split("\\.", 2);
        String payload = new String(Base64.getUrlDecoder().decode(parts[0]), StandardCharsets.UTF_8);
        byte[] sig;
        try {
            sig = Base64.getUrlDecoder().decode(parts[1]);
        } catch (IllegalArgumentException e) {
            throw new SecurityException("通行证签名段非法");
        }
        // 常数时间比较防时序侧信道（虽然本地演示风险低，但养成习惯）
        if (!MessageDigest.isEqual(hmac(payload), sig)) {
            throw new SecurityException("通行证签名验证失败（伪造或篡改）");
        }
        String[] f = payload.split("\\|");
        if (f.length != 4) {
            throw new SecurityException("通行证 payload 字段数非法");
        }
        UUID decisionId = UUID.fromString(f[0]);
        long exp = Long.parseLong(f[3]);
        if (Instant.now().getEpochSecond() > exp) {
            throw new SecurityException("通行证已过期");
        }
        var rows = jdbc.queryForList(
                "SELECT status, used_at, tool_name, args_digest FROM decision_ledger WHERE decision_id=?",
                decisionId);
        if (rows.isEmpty()) {
            throw new SecurityException("通行证对应审批单不存在");
        }
        var row = rows.get(0);
        if (!"approved".equals(row.get("status")) || row.get("used_at") != null) {
            throw new SecurityException("通行证已核销或审批单状态非法（防重放）");
        }
        if (!toolName.equals(f[1]) || !toolName.equals(row.get("tool_name"))) {
            throw new SecurityException("通行证工具名不匹配（防挪用到别的工具）");
        }
        if (!argsDigest.equals(f[2]) || !argsDigest.equals(row.get("args_digest"))) {
            throw new SecurityException("通行证参数摘要不匹配（参数被篡改）");
        }
        // 全关通过 → 核销（一次性，原子 compare-and-set）：条件 UPDATE 带 status='approved'
        //   AND used_at IS NULL，并检查影响行数。
        // 为什么不能只靠上面 SELECT 判定（check-then-act 竞态，用户裁决"修" m03625）：
        //   两个并发请求会同时读到 approved/未核销，双双 UPDATE 成功 → 一张通行证核销两次（双花）。
        //   把"状态判定 + 核销"压进一条原子 UPDATE：PG 行锁 + WHERE 在拿锁后重判最新行版本，
        //   只有抢到的那个 rows=1，另一个 rows=0 即拒。核销与判定不可分割。
        int consumed = jdbc.update(
                "UPDATE decision_ledger SET status='used', used_at=now()"
                        + " WHERE decision_id=? AND status='approved' AND used_at IS NULL",
                decisionId);
        if (consumed != 1) {
            throw new SecurityException("通行证已被核销或状态已变更（防并发双花）");
        }
    }

    private byte[] hmac(String payload) {
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(secret.getBytes(StandardCharsets.UTF_8), "HmacSHA256"));
            return mac.doFinal(payload.getBytes(StandardCharsets.UTF_8));
        } catch (Exception e) {
            throw new IllegalStateException("HMAC 计算失败", e);
        }
    }

    private static String base64Url(byte[] bytes) {
        return Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
    }

    private static String hex(byte[] bytes) {
        StringBuilder sb = new StringBuilder();
        for (byte b : bytes) {
            sb.append(String.format("%02x", b));
        }
        return sb.toString();
    }
}