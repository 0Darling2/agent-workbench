package com.opsintel.platform.eval;

import java.util.List;
import java.util.Map;

import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

/**
 * 评测存储 REST（阶段 2 / G2）。职责：收评测脚本的 run 报告、供查询（G2"评测 run 在 platform 库可查"）。
 * 契约②：X-Contract-Version=1 强制；评测脚本（eval/run_eval.py）是唯一写入方。
 * 为什么写入方是 Python 脚本而不是 Java：judge/检索都在 Python 生态（ragas 同生态），
 *   Java 只做存储与查询出口——容错/生态分工红线的又一例。
 */
@RestController
@RequestMapping("/api/eval")
public class EvalController {

    private final EvalStore store;

    public EvalController(EvalStore store) {
        this.store = store;
    }

    private void checkContract(String v) {
        if (!"1".equals(v)) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST,
                    "X-Contract-Version must be 1, got " + v);
        }
    }

    /** 收一份 run 报告：{runId, config, metrics, cases:[...]}；append-only。 */
    @PostMapping("/runs")
    public Map<String, Object> submitRun(
            @RequestHeader(value = "X-Contract-Version", required = false) String version,
            @RequestBody Map<String, Object> body) throws Exception {
        checkContract(version);
        String runId = (String) body.get("runId");
        @SuppressWarnings("unchecked")
        Map<String, Object> config = (Map<String, Object>) body.get("config");
        @SuppressWarnings("unchecked")
        Map<String, Object> metrics = (Map<String, Object>) body.get("metrics");
        @SuppressWarnings("unchecked")
        List<Map<String, Object>> cases = (List<Map<String, Object>>) body.get("cases");
        store.saveRun(runId, config, metrics, cases);
        return Map.of("runId", runId, "cases", cases.size());
    }

    /** run 列表：基线表演进史。 */
    @GetMapping("/runs")
    public List<Map<String, Object>> listRuns(
            @RequestHeader(value = "X-Contract-Version", required = false) String version) {
        checkContract(version);
        return store.listRuns();
    }

    /** 单 run 逐用例复盘。 */
    @GetMapping("/runs/{runId}/cases")
    public List<Map<String, Object>> listCases(
            @RequestHeader(value = "X-Contract-Version", required = false) String version,
            @PathVariable String runId) {
        checkContract(version);
        return store.listCases(runId);
    }
}