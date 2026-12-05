package com.opsintel.platform.business;

import io.github.resilience4j.bulkhead.BulkheadFullException;
import io.github.resilience4j.circuitbreaker.CallNotPermittedException;
import org.springframework.ai.tool.annotation.Tool;
import org.springframework.ai.tool.annotation.ToolParam;
import org.springframework.stereotype.Component;

import java.util.List;
import java.util.Map;
import java.util.function.Supplier;

/**
 * 业务分析域 MCP 工具面（评测驱动子项目 E4，用户裁决：5+2 个语义专工具，替换 lookup_inventory 桩）。
 *
 * <p>职责：把 {@link BusinessQueryService} 的七类取数能力以 @Tool 暴露，经 Spring AI MCP Server
 * （/mcp，streamable HTTP）供 engine 的 agent 调用。每个工具=一个语义动作（查值/走势/排行/占比/对比/
 * 默认值/周转），而非"一个万能 SQL 工具"——语义专工具让模型按意图选工具，参数面窄、可审计、易判分。
 *
 * <p>为什么全部 L0 只读：取数不改业务状态，无写操作 → 无需 Decision Gate 审批（与 create_ticket 的 L2 对照）。
 * 注册见 config/McpConfig（businessToolCallbackProvider）+ infra/migrations/V6（tool_registry 种子）。
 *
 * <p>阶段 4 容错：每个工具体经 guardQuery 包裹，捕获 Resilience4j 异常（熔断开 CallNotPermittedException /
 * 舱壁满 BulkheadFullException / 注入故障 BusinessDbException）→ 返回**结构化错误 JSON**（status=ERROR + error 码 + message），
 * 而非抛栈给模型。这就是 G4 要求的"MCP 返回结构化错误"：agent 拿到可读的失败原因，可据此告知用户/降级，不崩溃。
 *
 * <p>分层：本类=Tool 调用面（参数规范化 + 调 Service + 格式化文本 + 容错转译），SQL/口径在 BusinessQueryService。
 * MCP 参数名以本类 Java 形参为准（Spring AI 默认 camelCase：asOf/warehouse1/warehouse2），engine wrapper 照此传参。
 */
@Component
public class BusinessTools {

    private final BusinessQueryService query;

    public BusinessTools(BusinessQueryService query) {
        this.query = query;
    }

    /**
     * 容错转译闸（阶段 4）：执行取数动作，把 Resilience4j 的三类异常转成结构化错误 JSON。
     * 为什么返回 JSON 字符串而非抛异常：MCP 工具结果应是模型可读的文本；结构化错误让 agent 明确知道
     * "是熔断/舱壁/库故障"而非业务无数据，从而正确降级（告知用户系统繁忙），不把基础设施故障误当"无数据"。
     */
    private String guardQuery(Supplier<String> action) {
        try {
            return action.get();
        } catch (CallNotPermittedException e) {
            return errorJson("CIRCUIT_OPEN", "业务库熔断已打开，暂时拒绝取数（快速失败保护），请稍后重试");
        } catch (BulkheadFullException e) {
            return errorJson("BULKHEAD_FULL", "业务取数并发已满（舱壁隔离保护），请稍后重试");
        } catch (BusinessDbException e) {
            return errorJson("BUSINESS_DB_DOWN", "业务库不可用：" + e.getMessage());
        }
    }

    /** 结构化错误 JSON（手工拼，避免引 Jackson 依赖到工具面；字段固定便于 agent/评测识别）。 */
    private static String errorJson(String code, String message) {
        return "{\"status\":\"ERROR\",\"error\":\"" + code + "\",\"message\":\"" + message + "\"}";
    }

    @Tool(description = "查值：某仓库某 SKU 在某绝对日期的库存件数。warehouse 可给 WH-EAST/华东仓/wheast；"
            + "sku 形如 SKU-001；asOf 形如 2026-12-05（留空=参考日 2026-12-05）。返回库存件数。")
    public String query_value(
            @ToolParam(description = "仓库：WH-EAST/华东仓/华东/wheast 均可") String warehouse,
            @ToolParam(description = "SKU 编码，形如 SKU-001") String sku,
            @ToolParam(description = "绝对日期 yyyy-MM-dd，留空=2026-12-05", required = false) String asOf) {
        return guardQuery(() -> {
            String wh = query.resolveWarehouse(warehouse);
            String sk = query.resolveSku(sku);
            if (wh == null) {
                return "未找到仓库：" + warehouse + "（无法查值，请确认仓库名）";
            }
            if (sk == null) {
                return "未找到 SKU：" + sku + "（无数据，不存在该 SKU）";
            }
            Integer qty = query.currentValue(wh, sk, asOf);
            String date = (asOf == null || asOf.isBlank()) ? "2026-12-05" : asOf.trim();
            if (qty == null) {
                return wh + " " + sk + " 在 " + date + " 无库存快照（无数据，没有记录）";
            }
            return wh + " " + sk + " 在 " + date + " 库存=" + qty + " 件";
        });
    }

    @Tool(description = "走势：某仓库某 SKU 在冻结区间（2026-11-06..2026-12-05）的逐日库存序列。"
            + "返回完整 30 天日期:值序列，回答时须逐日完整转述，不得只给摘要。")
    public String query_trend(
            @ToolParam(description = "仓库：WH-EAST/华东仓/wheast 均可") String warehouse,
            @ToolParam(description = "SKU 编码，形如 SKU-001") String sku) {
        return guardQuery(() -> {
            String wh = query.resolveWarehouse(warehouse);
            String sk = query.resolveSku(sku);
            if (wh == null || sk == null) {
                return "未找到仓库或 SKU（无数据）：" + warehouse + " / " + sku;
            }
            List<Map<String, Object>> series = query.trend(wh, sk);
            if (series.isEmpty()) {
                return wh + " " + sk + " 无库存走势数据（无数据，没有记录）";
            }
            return wh + " " + sk + " 库存走势（逐日，共 " + series.size() + " 天）："
                    + BusinessQueryService.formatSeries(series);
        });
    }

    @Tool(description = "排行：周转最慢（滞销）的 top-k 个 SKU（仅有销量者，按周转天数降序）。"
            + "k 留空=3。返回有序 SKU 列表，回答时须保持顺序。")
    public String query_rank(
            @ToolParam(description = "取前 k 名，留空=3", required = false) Integer k) {
        return guardQuery(() -> {
            int top = (k == null || k <= 0) ? 3 : k;
            List<Map<String, Object>> ranking = query.ranking(top);
            if (ranking.isEmpty()) {
                return "无排行数据（无数据）";
            }
            return "周转最慢 top-" + top + "（有销量，按周转天数降序）："
                    + BusinessQueryService.formatRanking(ranking);
        });
    }

    @Tool(description = "占比：某仓库某 SKU 库存占该 SKU 全仓库存的百分比（同绝对日期）。"
            + "asOf 留空=2026-12-05。返回百分比数值。")
    public String query_share(
            @ToolParam(description = "仓库：WH-EAST/华东仓/wheast 均可") String warehouse,
            @ToolParam(description = "SKU 编码，形如 SKU-001") String sku,
            @ToolParam(description = "绝对日期 yyyy-MM-dd，留空=2026-12-05", required = false) String asOf) {
        return guardQuery(() -> {
            String wh = query.resolveWarehouse(warehouse);
            String sk = query.resolveSku(sku);
            if (wh == null || sk == null) {
                return "未找到仓库或 SKU（无数据）：" + warehouse + " / " + sku;
            }
            Double pct = query.share(wh, sk, asOf);
            String date = (asOf == null || asOf.isBlank()) ? "2026-12-05" : asOf.trim();
            if (pct == null) {
                return wh + " " + sk + " 在 " + date + " 无库存数据（无数据，无法计算占比）";
            }
            return wh + " " + sk + " 在 " + date + " 占该 SKU 全仓库存=" + pct + " %";
        });
    }

    @Tool(description = "对比：同一 SKU 同一绝对日期，warehouse1 比 warehouse2 的库存多多少件（差值=wh1-qty 减 wh2-qty）。"
            + "asOf 留空=2026-12-05。返回差值件数（可为负）。")
    public String query_compare(
            @ToolParam(description = "仓库1（被减数）：WH-EAST/华东仓 等") String warehouse1,
            @ToolParam(description = "仓库2（减数）：WH-SOUTH/华南仓 等") String warehouse2,
            @ToolParam(description = "SKU 编码，形如 SKU-001") String sku,
            @ToolParam(description = "绝对日期 yyyy-MM-dd，留空=2026-12-05", required = false) String asOf) {
        return guardQuery(() -> {
            String w1 = query.resolveWarehouse(warehouse1);
            String w2 = query.resolveWarehouse(warehouse2);
            String sk = query.resolveSku(sku);
            if (w1 == null || w2 == null || sk == null) {
                return "未找到仓库或 SKU（无数据）：" + warehouse1 + " / " + warehouse2 + " / " + sku;
            }
            Integer diff = query.compare(w1, w2, sk, asOf);
            String date = (asOf == null || asOf.isBlank()) ? "2026-12-05" : asOf.trim();
            if (diff == null) {
                return w1 + "/" + w2 + " " + sk + " 在 " + date + " 无库存数据（无数据，无法对比）";
            }
            return sk + " 在 " + date + " " + w1 + " 比 " + w2 + " 库存多 " + diff + " 件（差值=" + diff + "）";
        });
    }

    @Tool(description = "默认值：某 SKU 的安全库存默认件数（sku.safety_stock_default）。返回默认值件数。")
    public String query_default(
            @ToolParam(description = "SKU 编码，形如 SKU-001") String sku) {
        return guardQuery(() -> {
            String sk = query.resolveSku(sku);
            if (sk == null) {
                return "未找到 SKU：" + sku + "（无数据，不存在该 SKU）";
            }
            Integer def = query.safetyDefault(sk);
            if (def == null) {
                return sk + " 无安全库存默认值（无数据）";
            }
            return sk + " 安全库存默认值=" + def + " 件";
        });
    }

    @Tool(description = "周转：某仓库某 SKU 的库存周转天数（口径 AVG(qty)*30/SUM(销量)）。"
            + "无销量（滞销 SKU）→ 周转天数无定义，须如实报告无数据，不得编造数值。")
    public String query_turnover(
            @ToolParam(description = "仓库：WH-EAST/华东仓/wheast 均可") String warehouse,
            @ToolParam(description = "SKU 编码，形如 SKU-001") String sku) {
        return guardQuery(() -> {
            String wh = query.resolveWarehouse(warehouse);
            String sk = query.resolveSku(sku);
            if (wh == null || sk == null) {
                return "未找到仓库或 SKU（无数据）：" + warehouse + " / " + sku;
            }
            Double days = query.turnover(wh, sk);
            if (days == null) {
                return wh + " " + sk + " 周转天数无定义（无销量，无法计算，无数据）";
            }
            return wh + " " + sk + " 周转天数=" + days + " 天";
        });
    }
}