package com.opsintel.platform.eval;

import java.util.List;
import java.util.Map;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

import com.fasterxml.jackson.databind.ObjectMapper;

/**
 * evalstore 仓储（阶段 2 / G2）。职责：评测 run 与逐用例结果的 append-only 落库与查询。
 * 为什么 JdbcTemplate 直写：报表型 append-only 表，SQL 透明可审计（面试能指着 SQL 讲隔离与索引）；
 *   jsonb 用 PGobject 显式构造，避免 ORM 把 json 字符串当普通 text 写进去导致查询侧 cast 炸。
 * 数据归属红线：评测数据只落 platform 库，engine 不碰（engine 只产出检索结果）。
 */
@Repository
public class EvalStore {

    private final JdbcTemplate jdbc;
    private final ObjectMapper mapper = new ObjectMapper();

    public EvalStore(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    /** jsonb 参数：序列化成字符串 + SQL 侧 ?::jsonb 显式 cast。
     *  为什么不用 PGobject：驱动是 runtime scope（编译期不该依赖驱动类），cast 写法编译零耦合。 */
    private String jsonb(Object value) throws Exception {
        return mapper.writeValueAsString(value);
    }

    /** 落一个 run + 全部用例（单事务：要么整份证据在，要么不在，防半份基线表误导对比）。 */
    @org.springframework.transaction.annotation.Transactional
    public void saveRun(String runId, Map<String, Object> config, Map<String, Object> metrics,
                        List<Map<String, Object>> cases) throws Exception {
        jdbc.update("INSERT INTO eval_run(run_id, config, metrics, case_count)"
                        + " VALUES (?,?::jsonb,?::jsonb,?)",
                runId, jsonb(config), jsonb(metrics), cases.size());
        for (Map<String, Object> c : cases) {
            // detail 存整条用例 payload（v2 富结构 group/channel/action/passed/score/reason/extracted）；
            // G2 专有列 kind/hit/faithfulness 对 v2 为 null（V5 已放开 NOT NULL），旧 G2 行仍带值。
            jdbc.update("INSERT INTO eval_case_result(run_id, case_id, kind, hit, faithfulness,"
                            + " retrieved_doc_ids, answer, judge_reason, detail)"
                            + " VALUES (?,?,?,?,?,?::jsonb,?,?,?::jsonb)",
                    runId, c.get("case_id"), c.get("kind"), c.get("hit"), c.get("faithfulness"),
                    jsonb(c.get("retrieved_doc_ids")), c.get("answer"), c.get("judge_reason"), jsonb(c));
        }
    }

    /** 读侧 jsonb 解包：SELECT 里 ::text  cast 成字符串再 Jackson 解析回 Map/List。
     *  为什么：queryForList 直接返回驱动的 PGobject，Jackson 会把它序列化成
     *  {"type":"jsonb","value":"...","null":false} 漏给前端（G2 断言2 取不到 cross_pass 的根因）。
     *  与写侧同一哲学：编译期零驱动耦合，json 边界显式可控。 */
    private Object parseJson(Object textValue) {
        if (textValue == null) {
            return null;
        }
        try {
            return mapper.readValue(textValue.toString(), Object.class);
        } catch (Exception e) {
            throw new IllegalStateException("jsonb 文本解析失败: " + textValue, e);
        }
    }

    /** run 列表（新→旧）：前端/面试演示"改进前后两张表"的数据源。 */
    public List<Map<String, Object>> listRuns() {
        List<Map<String, Object>> rows = jdbc.queryForList(
                "SELECT run_id, started_at, config::text AS config, metrics::text AS metrics,"
                        + " case_count FROM eval_run ORDER BY started_at DESC");
        for (Map<String, Object> row : rows) {
            row.put("config", parseJson(row.get("config")));
            row.put("metrics", parseJson(row.get("metrics")));
        }
        return rows;
    }

    /** 单 run 逐用例：复盘越权/低分用例靠它。detail 承载 v2 富结构（group/channel/action/passed/score）。 */
    public List<Map<String, Object>> listCases(String runId) {
        List<Map<String, Object>> rows = jdbc.queryForList(
                "SELECT case_id, kind, hit, faithfulness, retrieved_doc_ids::text AS retrieved_doc_ids,"
                        + " answer, judge_reason, detail::text AS detail"
                        + " FROM eval_case_result WHERE run_id=? ORDER BY case_id",
                runId);
        for (Map<String, Object> row : rows) {
            row.put("retrieved_doc_ids", parseJson(row.get("retrieved_doc_ids")));
            row.put("detail", parseJson(row.get("detail")));
        }
        return rows;
    }
}