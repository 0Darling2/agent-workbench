package com.opsintel.platform.billing;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

/**
 * 计费服务（阶段 7 / G7，用户裁决 m07906：可观测 = 计费表 + 一页数字表）。
 *
 * 职责：收 engine 计费中间件上报的 token 用量、按单价表算成本入库、出汇总（一页数字表的"单任务成本"腿）。
 * 分层：本仓库无独立 Mapper，Service 内嵌 JdbcTemplate 兼 DAO（AGENTS §6 约定，理由：SQL 就地可审计）。
 *
 * 为什么算钱在 platform 而不是 engine：单价是业务数据，归 platform 库（数据归属红线）；
 *   engine 只报"用了什么模型、多少 token"，不碰价格——将来换价/对账都在平台侧闭环。
 * 为什么 cost_micros 入库时算好而不是查询时算：改价不回溯历史账单（留痕哲学，同 eval append-only）。
 */
@Service
public class BillingService {

    private final JdbcTemplate jdbc;

    public BillingService(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    /**
     * 记一笔用量并返回成本。
     * 单价现查不缓存：billing_model_price 是几行的小表，改价即时生效，没有缓存一致性问题。
     * 未知模型按 0 价入账（fail-open）：计费是旁路可观测，不能因为没配价就拒绝记账丢数据。
     */
    public Map<String, Object> recordUsage(String threadId, String preset, String model,
                                           int inputTokens, int outputTokens) {
        List<Map<String, Object>> prices = jdbc.queryForList(
                "SELECT input_micros_per_1m, output_micros_per_1m FROM billing_model_price WHERE model = ?",
                model);
        long inPrice = 0L;
        long outPrice = 0L;
        if (!prices.isEmpty()) {
            inPrice = ((Number) prices.get(0).get("input_micros_per_1m")).longValue();
            outPrice = ((Number) prices.get(0).get("output_micros_per_1m")).longValue();
        }
        // 成本(微元) = tokens × 单价(微元/百万token) ÷ 1e6；全 long 整数运算，避免浮点对账误差
        long costMicros = (((long) inputTokens * inPrice) + ((long) outputTokens * outPrice)) / 1_000_000L;
        jdbc.update("INSERT INTO billing_usage (thread_id, preset, model, input_tokens, output_tokens, cost_micros)"
                + " VALUES (?,?,?,?,?,?)", threadId, preset, model, inputTokens, outputTokens, costMicros);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("status", "RECORDED");
        out.put("model", model);
        out.put("costMicros", costMicros);
        return out;
    }

    /** 最近流水（管理端账单页用）；limit 夹在 1..500 防止一把拖全表。 */
    public List<Map<String, Object>> recent(int limit) {
        return jdbc.queryForList(
                "SELECT id, thread_id, preset, model, input_tokens, output_tokens, cost_micros, created_at"
                        + " FROM billing_usage ORDER BY id DESC LIMIT ?",
                Math.min(Math.max(limit, 1), 500));
    }

    /**
     * 汇总：总账 + 按模型 + 按 preset + 单任务平均成本。
     * "单任务成本"口径 = 按 thread_id 聚合总成本再取平均（子代理/异步深研透传父 thread_id，钱自然归到同一任务）。
     */
    public Map<String, Object> summary() {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("totals", jdbc.queryForMap(
                "SELECT COUNT(*) AS calls,"
                        + " COALESCE(SUM(input_tokens),0) AS input_tokens,"
                        + " COALESCE(SUM(output_tokens),0) AS output_tokens,"
                        + " COALESCE(SUM(cost_micros),0) AS cost_micros FROM billing_usage"));
        out.put("perModel", jdbc.queryForList(
                "SELECT model, COUNT(*) AS calls, SUM(input_tokens) AS input_tokens,"
                        + " SUM(output_tokens) AS output_tokens, SUM(cost_micros) AS cost_micros"
                        + " FROM billing_usage GROUP BY model ORDER BY cost_micros DESC"));
        out.put("perPreset", jdbc.queryForList(
                "SELECT preset, COUNT(*) AS calls, SUM(cost_micros) AS cost_micros"
                        + " FROM billing_usage GROUP BY preset ORDER BY cost_micros DESC"));
        out.put("avgCostPerThreadMicros", jdbc.queryForMap(
                "SELECT COALESCE(AVG(c),0)::bigint AS avg_micros"
                        + " FROM (SELECT SUM(cost_micros) AS c FROM billing_usage GROUP BY thread_id) t"));
        return out;
    }
}
