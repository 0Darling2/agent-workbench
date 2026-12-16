package com.opsintel.platform.auth;

import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.security.SecureRandom;
import java.security.spec.InvalidKeySpecException;
import java.util.Base64;
import javax.crypto.SecretKeyFactory;
import javax.crypto.spec.PBEKeySpec;

/**
 * 口令哈希工具（阶段 7 加餐：JWT 登录认证，裁决 m09983）。
 *
 * 职责：明文口令 → PBKDF2 哈希（存 app_user.password_hash）；登录时重算比对。
 * 为什么用 JDK 自带 PBKDF2 而不引 spring-security-crypto：
 *   任务书约束"别引 Spring Security 全家桶"（m09950）；PBKDF2WithHmacSHA256 是 JDK
 *   SecretKeyFactory 内置算法，零新依赖即可达到"慢哈希+随机盐"的口令存储基线。
 * 为什么 210000 轮：OWASP 对 PBKDF2-HMAC-SHA256 的推荐下限（2023 版为 60 万，本项目 dev
 *   演示取 21 万平衡登录延迟约 0.1s 与离线爆破成本；参数写进哈希串本身，将来升轮次可平滑迁移）。
 * 存储格式：pbkdf2$<迭代数>$<盐Base64>$<哈希Base64>——自描述，verify 按串内参数重算，
 *   改迭代数不需要迁库（旧串仍按旧轮次验证）。
 *
 * 入参/出参见各方法注释；纯静态工具类，无状态、线程安全（SecureRandom 实例本身线程安全）。
 */
public final class PasswordUtil {

    /** JDK 内置慢哈希算法名（PBKDF2 + HMAC-SHA256 伪随机函数） */
    private static final String ALGORITHM = "PBKDF2WithHmacSHA256";
    /** 迭代轮次：见类头"为什么 210000 轮" */
    private static final int ITERATIONS = 210_000;
    /** 盐长度（字节）：16B=128bit，随机盐让同口令双哈希必不同，彩虹表失效 */
    private static final int SALT_BYTES = 16;
    /** 派生密钥长度（bit）：256bit 与 HMAC-SHA256 输出等宽，不浪费也不截断 */
    private static final int KEY_BITS = 256;
    /** 哈希串前缀（自描述格式的第一段），verify 用它确认"这是我认识的格式" */
    private static final String PREFIX = "pbkdf2";

    private PasswordUtil() {
        // 工具类禁止实例化
    }

    /**
     * 明文口令 → 存储用哈希串。
     *
     * @param raw 明文口令（非空）
     * @return 形如 pbkdf2$210000$<盐B64>$<哈希B64> 的自描述串
     * 为什么每次调用都新取盐：注册/改密场景天然一次一盐；测试"同密码双哈希不同"即验证此点。
     */
    public static String hash(String raw) {
        if (raw == null || raw.isEmpty()) {
            throw new IllegalArgumentException("口令不能为空");
        }
        byte[] salt = new byte[SALT_BYTES];
        new SecureRandom().nextBytes(salt); // 必须密码学随机源；Random 的种子可预测，禁用
        byte[] dk = pbkdf2(raw.toCharArray(), salt, ITERATIONS);
        Base64.Encoder b64 = Base64.getEncoder();
        return PREFIX + "$" + ITERATIONS + "$" + b64.encodeToString(salt) + "$" + b64.encodeToString(dk);
    }

    /**
     * 校验明文口令与存储哈希是否匹配（登录用）。
     *
     * @param raw    用户敲的明文口令
     * @param stored 库里存的哈希串（hash() 的产物）
     * @return true=口令正确；false=口令错误（对外统一话术，不区分原因）
     * 为什么格式坏了抛 IllegalStateException 而不是返回 false：
     *   口令错是业务事件（401），哈希串格式坏是配置/数据事故（该炸出来修），混在一起会掩盖真 bug。
     * 为什么用 MessageDigest.isEqual：常数时间比较，防"逐字节短路"时序侧信道（同 JWT 验签纪律）。
     */
    public static boolean verify(String raw, String stored) {
        if (raw == null || stored == null) {
            return false; // null 直接算失败，不炸（调用方拿到 401 即可）
        }
        String[] parts = stored.split("\\$", 4); // limit=4：最后一段哈希 B64 里不会再有 $，前三段各占一个
        if (parts.length != 4 || !PREFIX.equals(parts[0])) {
            throw new IllegalStateException("password_hash 格式非法（期望 pbkdf2$迭代$盐$哈希）: " + stored);
        }
        int iterations;
        try {
            iterations = Integer.parseInt(parts[1]);
        } catch (NumberFormatException e) {
            throw new IllegalStateException("password_hash 迭代数非法: " + parts[1], e);
        }
        byte[] salt = Base64.getDecoder().decode(parts[2]);
        byte[] expected = Base64.getDecoder().decode(parts[3]);
        byte[] actual = pbkdf2(raw.toCharArray(), salt, iterations); // 按串内记录的轮次重算（支持平滑升轮）
        return MessageDigest.isEqual(expected, actual);
    }

    /**
     * PBKDF2 派生（内部收敛点：hash 与 verify 共用同一实现，保证两边参数永不走岔）。
     */
    private static byte[] pbkdf2(char[] password, byte[] salt, int iterations) {
        try {
            PBEKeySpec spec = new PBEKeySpec(password, salt, iterations, KEY_BITS);
            return SecretKeyFactory.getInstance(ALGORITHM).generateSecret(spec).getEncoded();
        } catch (NoSuchAlgorithmException | InvalidKeySpecException e) {
            // JDK 标配算法走到这里=运行环境异常，属于"必须炸"的类别
            throw new IllegalStateException("PBKDF2 计算失败", e);
        }
    }
}
