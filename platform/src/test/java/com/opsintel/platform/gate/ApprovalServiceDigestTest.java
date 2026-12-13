package com.opsintel.platform.gate;

import org.junit.jupiter.api.Test;

import java.util.LinkedHashMap;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * ApprovalService.computeArgsDigest 单测（阶段 7 / G7 tests 补齐）。
 *
 * 为什么单测摘要：它是审批通行证"参数篡改防线"的地基——摘要算法若对参数顺序敏感，
 * 同一组参数两次调用会算出不同 digest，合法重试会被误拒（G3 断言 2c 的反面）。
 * 只测纯函数路径（不碰 JdbcTemplate），所以 jdbc 传 null 是安全的。
 */
class ApprovalServiceDigestTest {

    private final ApprovalService svc = new ApprovalService(null, "unit-test-secret", 600);

    @Test
    void digestIsStableAcrossKeyOrder() {
        // {a,b} 与 {b,a} 必须同摘要：TreeMap 排序的意义所在
        Map<String, Object> ab = new LinkedHashMap<>();
        ab.put("title", "滞销处理");
        ab.put("requester", "u_ops_alice");
        Map<String, Object> ba = new LinkedHashMap<>();
        ba.put("requester", "u_ops_alice");
        ba.put("title", "滞销处理");
        assertEquals(svc.computeArgsDigest(ab), svc.computeArgsDigest(ba));
    }

    @Test
    void digestChangesWhenAnyArgChanges() {
        // 改一个字段摘要就对不上 → 篡改必被 verifyAndConsume 拒绝
        Map<String, Object> a = Map.of("title", "滞销处理", "priority", "normal");
        Map<String, Object> b = Map.of("title", "滞销处理", "priority", "urgent");
        assertNotEquals(svc.computeArgsDigest(a), svc.computeArgsDigest(b));
    }

    @Test
    void digestIsLowercaseSha256Hex() {
        String d = svc.computeArgsDigest(Map.of("k", "v"));
        assertEquals(64, d.length(), "SHA-256 hex 应恰为 64 字符");
        assertTrue(d.matches("[0-9a-f]{64}"), "应为小写 hex，实际: " + d);
    }

    @Test
    void digestOfEmptyMapIsDeterministic() {
        assertEquals(svc.computeArgsDigest(Map.of()), svc.computeArgsDigest(Map.of()));
    }
}
