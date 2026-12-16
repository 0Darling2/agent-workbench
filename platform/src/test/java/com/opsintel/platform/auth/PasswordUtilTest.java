package com.opsintel.platform.auth;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * PasswordUtil 单测（阶段 7 加餐：JWT 登录认证，裁决 m09983）。
 *
 * 为什么单测口令工具（AGENTS §9：单测优先打"沉默故障"）：verify 返回 false 不抛异常——
 *   如果算法参数写歪（轮次/盐解析错位），表现是"所有用户永远登不进来"或更糟"错误口令也能过"，
 *   都是不炸但歪的沉默故障，必须用测试钉死。
 * 只测纯静态函数，不碰数据库；哈希串格式与 V9 种子数据同构（pbkdf2$210000$盐$哈希），
 *   测试通过即证明 Java 端与生成种子用的 Python hashlib.pbkdf2_hmac 参数完全兼容。
 */
class PasswordUtilTest {

    @Test
    void hashThenVerifySucceeds() {
        String h = PasswordUtil.hash("alice123");
        assertTrue(PasswordUtil.verify("alice123", h), "正确口令必须通过");
    }

    @Test
    void wrongPasswordRejected() {
        String h = PasswordUtil.hash("alice123");
        assertFalse(PasswordUtil.verify("alice124", h), "错一个字符必须拒绝");
        assertFalse(PasswordUtil.verify("", h), "空口令必须拒绝");
    }

    @Test
    void samePasswordDifferentSaltDifferentHash() {
        // 随机盐的存在证明：同口令两次哈希必不同，但都能验过（彩虹表失效，验证不受影响）
        String h1 = PasswordUtil.hash("bob123");
        String h2 = PasswordUtil.hash("bob123");
        assertNotEquals(h1, h2, "随机盐应让同口令双哈希不同");
        assertTrue(PasswordUtil.verify("bob123", h1));
        assertTrue(PasswordUtil.verify("bob123", h2));
    }

    @Test
    void hashFormatIsSelfDescribing() {
        String h = PasswordUtil.hash("carol123");
        String[] parts = h.split("\\$", 4);
        assertEquals(4, parts.length, "格式应为 pbkdf2$迭代$盐$哈希 四段");
        assertEquals("pbkdf2", parts[0]);
        assertEquals("210000", parts[1], "迭代数应写进串内（升轮次可平滑迁移）");
    }

    @Test
    void seedHashFromV9Verifies() {
        // V9__app_user.sql 里 alice 的种子哈希（Python hashlib 生成）：Java 端必须验得过，
        // 这条过了才证明"库里的哈希 + 用户敲 alice123"能登录成功（跨语言参数兼容性实证）
        String seed = "pbkdf2$210000$dFqvLmsHOr2lCKyw1dDv5w==$WyMpRD35A5cj3p2t+RUUMbE/4jH3dA2OvHeIWZwbM44=";
        assertTrue(PasswordUtil.verify("alice123", seed), "V9 种子哈希必须与 Java 实现兼容");
        assertFalse(PasswordUtil.verify("wrong-pass", seed));
    }

    @Test
    void malformedStoredHashThrows() {
        // 格式坏=数据/配置事故，必须炸出来修（IllegalStateException），不能静默算"口令错"
        assertThrows(IllegalStateException.class, () -> PasswordUtil.verify("x", "not-a-hash"));
        assertThrows(IllegalStateException.class, () -> PasswordUtil.verify("x", "pbkdf2$abc$salt$hash"));
    }

    @Test
    void nullInputsRejectedSafely() {
        assertFalse(PasswordUtil.verify(null, PasswordUtil.hash("x")), "null 口令直接算失败，不抛 NPE");
        assertFalse(PasswordUtil.verify("x", null));
        assertThrows(IllegalArgumentException.class, () -> PasswordUtil.hash(null));
    }
}
