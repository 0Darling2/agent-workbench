package com.opsintel.platform.business;

import io.github.resilience4j.bulkhead.annotation.Bulkhead;
import io.github.resilience4j.circuitbreaker.annotation.CircuitBreaker;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * 业务分析域取数服务（评测驱动子项目 E4，用户裁决：语义专工具）。
 *
 * <p>职责：把冻结业务库（V4：warehouse/sku/inventory_snapshot/orders）按 wiki/05 口径算成
 * 查值/走势/排行/占比/对比/默认值/周转七类语义结果，供 {@link BusinessTools} 经 MCP 暴露给 engine。
 *
 * <p>为什么独立 Service 而非把 SQL 塞进 @Tool 方法：与 TicketService 同分层哲学——
 * Tool 层只做"参数规范化 + 调 Service + 格式化文本"，SQL 与口径集中在 Service 便于审计与复算
 * （评测标准答案也由同一口径独立算出，见 scripts/gen_eval_set.py，二者必须一致）。
 *
 * <p>数据归属：opsintel_platform 库（架构红线：业务数据在 Java 侧）。只读，无写操作，故全部 L0。
 *
 * <p>口径来源：docs/wiki/05-metric-definitions.md（写死，改口径=改评测标尺，须同步重算标准答案）。
 *
 * <p>阶段 4 容错：每个公开取数方法挂 @CircuitBreaker/@Retry/@Bulkhead（共享实例 businessDb），
 * 方法体首行调 fault.guard() 命中注入故障。DB 挂/慢查询 → 熔断打开 → 后续调用快速失败（CallNotPermittedException），
 * 由 BusinessTools 转成结构化错误返回给 agent。容错分工红线：业务故障归 Java Resilience4j（模型故障归 Python middleware）。
 */
@Service
public class BusinessQueryService {

    private final JdbcTemplate jdbc;
    private final FaultInjector fault;

    /** 参考日（数据冻结绝对日期，wiki/05）：缺省 asOf 时用它，不用"今天"等相对时间。 */
    private static final String DEFAULT_AS_OF = "2026-12-05";
    /** 周转天数窗口（30 天，与冻结区间 2026-11-06..12-05 一致）。 */
    private static final int DAYS = 30;

    public BusinessQueryService(JdbcTemplate jdbc, FaultInjector fault) {
        this.jdbc = jdbc;
        this.fault = fault;
    }

    /**
     * 仓库解析：把用户/模型给的各种写法归一到 warehouse_id。
     * 入参 w 可能是 "WH-EAST" / "华东仓" / "华东" / "wheast"（口语错字组会小写去横杠）。
     * 出参：warehouse_id（如 WH-EAST）；解析不到返回 null（调用方据此报"未找到仓库"，不编造）。
     * 为什么容错多种写法：口语错字组（EV 鲁棒题）故意给 "wheast"，取数通道必须能解析，否则该组全失败。
     */
    @CircuitBreaker(name = "businessDb")
    @Bulkhead(name = "businessDb")
    public String resolveWarehouse(String w) {
        fault.guard();   // 故障闸：DB_DOWN 抛 BusinessDbException / SLOW 休眠，命中注入故障
        if (w == null || w.isBlank()) {
            return null;
        }
        String raw = w.trim();
        // 口语归一：wheast / WH-EAST / wh-east → 统一大写带横杠形式再试
        String upper = raw.toUpperCase().replace(" ", "");
        String normalized = upper.startsWith("WH") && !upper.contains("-")
                ? "WH-" + upper.substring(2) : upper;
        // 先按 id / 归一 id 精确查，再按中文名 / 区域名查
        List<String> ids = jdbc.queryForList(
                "SELECT warehouse_id FROM warehouse WHERE warehouse_id = ? OR warehouse_id = ? "
                        + "OR name = ? OR region = ? OR name = ?",
                String.class, raw, normalized, raw, raw, raw + "仓");
        return ids.isEmpty() ? null : ids.get(0);
    }

    /**
     * SKU 解析：归一 "sku001" / "SKU001" / "SKU-001" → SKU-001，并校验存在。
     * 出参：sku_id 或 null。为什么校验存在：范围外/无数据题可能给不存在的 SKU，须如实报无而非编造。
     */
    @CircuitBreaker(name = "businessDb")
    @Bulkhead(name = "businessDb")
    public String resolveSku(String s) {
        fault.guard();
        if (s == null || s.isBlank()) {
            return null;
        }
        String raw = s.trim().toUpperCase().replace(" ", "");
        String normalized = raw.startsWith("SKU") && !raw.contains("-")
                ? "SKU-" + raw.substring(3) : raw;
        List<String> ids = jdbc.queryForList(
                "SELECT sku_id FROM sku WHERE sku_id = ? OR sku_id = ?", String.class, raw, normalized);
        return ids.isEmpty() ? null : ids.get(0);
    }

    /** 查值（wiki/05 §2）：某绝对日期/仓/SKU 的库存件数。无快照返回 null。 */
    @CircuitBreaker(name = "businessDb")
    @Bulkhead(name = "businessDb")
    public Integer currentValue(String warehouseId, String skuId, String asOf) {
        fault.guard();
        String date = (asOf == null || asOf.isBlank()) ? DEFAULT_AS_OF : asOf.trim();
        List<Integer> r = jdbc.queryForList(
                "SELECT qty FROM inventory_snapshot WHERE snapshot_date = ?::date "
                        + "AND warehouse_id = ? AND sku_id = ?",
                Integer.class, date, warehouseId, skuId);
        return r.isEmpty() ? null : r.get(0);
    }

    /** 走势（wiki/05 §3）：区间逐日 qty 序列，按日期升序。出参 [{date,qty}]。 */
    @CircuitBreaker(name = "businessDb")
    @Bulkhead(name = "businessDb")
    public List<Map<String, Object>> trend(String warehouseId, String skuId) {
        fault.guard();
        return jdbc.queryForList(
                "SELECT snapshot_date::text AS date, qty FROM inventory_snapshot "
                        + "WHERE warehouse_id = ? AND sku_id = ? ORDER BY snapshot_date",
                warehouseId, skuId);
    }

    /**
     * 周转天数（wiki/05 §1）：AVG(qty)*30 / SUM(orders.qty, status<>cancelled)。
     * 无销量（滞销 SKU-041..050）→ NULL（无定义），调用方据此报"无数据"，不得编造数值。
     */
    @CircuitBreaker(name = "businessDb")
    @Bulkhead(name = "businessDb")
    public Double turnover(String warehouseId, String skuId) {
        fault.guard();
        List<Double> r = jdbc.queryForList(
                "WITH inv AS (SELECT AVG(qty) a FROM inventory_snapshot "
                        + "WHERE warehouse_id = ? AND sku_id = ?), "
                        + "s AS (SELECT SUM(qty) t FROM orders WHERE status <> 'cancelled' "
                        + "AND warehouse_id = ? AND sku_id = ?) "
                        + "SELECT ROUND(inv.a * ? / NULLIF(s.t, 0), 1) FROM inv, s",
                Double.class, warehouseId, skuId, warehouseId, skuId, DAYS);
        return r.isEmpty() ? null : r.get(0);
    }

    /**
     * 排行（wiki/05 §4）：滞销 top-k = 周转天数 DESC（仅有销量者，无定义不混入）。
     * 出参 [{sku,warehouse,days}]，与 gen_eval_set.turnover_ranking 同 SQL（保证评测/取数一致）。
     */
    @CircuitBreaker(name = "businessDb")
    @Bulkhead(name = "businessDb")
    public List<Map<String, Object>> ranking(int k) {
        fault.guard();
        return jdbc.queryForList(
                "WITH inv AS (SELECT warehouse_id, sku_id, AVG(qty) a "
                        + "FROM inventory_snapshot GROUP BY 1, 2), "
                        + "s AS (SELECT warehouse_id, sku_id, SUM(qty) t FROM orders "
                        + "WHERE status <> 'cancelled' GROUP BY 1, 2) "
                        + "SELECT i.sku_id AS sku, i.warehouse_id AS warehouse, "
                        + "ROUND(i.a * ? / NULLIF(s.t, 0), 1) AS days "
                        + "FROM inv i JOIN s s USING (warehouse_id, sku_id) "
                        + "WHERE s.t > 0 ORDER BY days DESC LIMIT ?",
                DAYS, k);
    }

    /**
     * 占比（wiki/05 §5）：某仓某 SKU 库存 占 该 SKU 全仓库存 的百分比（同绝对日期）。
     * 关键：分母 SUM(qty) 必须跨全仓（窗口不能先按 warehouse_id 过滤），分子才是该仓 qty。
     * 用条件聚合一次算出：100 * SUM(该仓 qty) / SUM(全仓 qty)。
     * 注意：gen_eval_set.share 旧 SQL 先过滤 warehouse_id 再 SUM OVER() → 恒 100%（ground-truth 缺陷）；
     * 用户裁决 m03138 已修 gen SQL 为条件聚合 + 重冻结 v2.2，本服务与评测标尺现一致（同口径）。
     */
    @CircuitBreaker(name = "businessDb")
    @Bulkhead(name = "businessDb")
    public Double share(String warehouseId, String skuId, String asOf) {
        fault.guard();
        String date = (asOf == null || asOf.isBlank()) ? DEFAULT_AS_OF : asOf.trim();
        List<Double> r = jdbc.queryForList(
                "SELECT ROUND(100.0 * SUM(CASE WHEN warehouse_id = ? THEN qty ELSE 0 END) "
                        + "/ NULLIF(SUM(qty), 0), 1) "
                        + "FROM inventory_snapshot WHERE snapshot_date = ?::date AND sku_id = ?",
                Double.class, warehouseId, date, skuId);
        return r.isEmpty() ? null : r.get(0);
    }

    /** 对比（wiki/05 §6）：两仓同 SKU 同日期库存差值（wh1 - wh2）。任一仓无快照返回 null。 */
    @CircuitBreaker(name = "businessDb")
    @Bulkhead(name = "businessDb")
    public Integer compare(String wh1, String wh2, String skuId, String asOf) {
        fault.guard();
        Integer a = currentValue(wh1, skuId, asOf);
        Integer b = currentValue(wh2, skuId, asOf);
        return (a == null || b == null) ? null : a - b;
    }

    /** 默认值（wiki/05 §7）：sku.safety_stock_default 安全库存默认件数。 */
    @CircuitBreaker(name = "businessDb")
    @Bulkhead(name = "businessDb")
    public Integer safetyDefault(String skuId) {
        fault.guard();
        List<Integer> r = jdbc.queryForList(
                "SELECT safety_stock_default FROM sku WHERE sku_id = ?", Integer.class, skuId);
        return r.isEmpty() ? null : r.get(0);
    }

    /** 把走势序列格式化成"日期:值"紧凑串，供 Tool 层返回（agent 须逐日verbatim转述，判分按全序列命中）。 */
    public static String formatSeries(List<Map<String, Object>> series) {
        List<String> parts = new ArrayList<>();
        for (Map<String, Object> row : series) {
            parts.add(row.get("date") + ":" + row.get("qty"));
        }
        return String.join(", ", parts);
    }

    /** 把排行格式化成有序列表文本（SKU 顺序敏感，判分按子序列命中）。 */
    public static String formatRanking(List<Map<String, Object>> ranking) {
        List<String> parts = new ArrayList<>();
        int i = 1;
        for (Map<String, Object> row : ranking) {
            parts.add(i++ + ". " + row.get("sku") + "（" + row.get("warehouse") + "）"
                    + row.get("days") + " 天");
        }
        return String.join("; ", parts);
    }

    /** 供 Tool 层复用的有序结果容器（保持插入序，便于格式化）。 */
    public static Map<String, Object> row(Object... kv) {
        Map<String, Object> m = new LinkedHashMap<>();
        for (int i = 0; i + 1 < kv.length; i += 2) {
            m.put(String.valueOf(kv[i]), kv[i + 1]);
        }
        return m;
    }
}