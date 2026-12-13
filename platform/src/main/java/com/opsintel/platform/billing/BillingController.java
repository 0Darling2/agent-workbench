package com.opsintel.platform.billing;

import java.util.List;
import java.util.Map;

import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

/**
 * 计费 REST（阶段 7 / G7）。
 *
 * 两扇门（AGENTS §6）：
 *   POST /api/billing/usage —— 给 engine 计费中间件调（机器门），契约② X-Contract-Version=1 强制；
 *   GET  /api/billing/usage|summary —— 给管理端（Vue admin）与人调（人门），只读不验契约头（与 registry 列表同风格）。
 * 为什么写入必须带契约头：写路径跨语言（Python→Java），契约版本不符直接 400，防止 engine 旧版悄悄写脏账。
 * 为什么不建 DTO：body 结构极简（5 个标量），Map 直取 + 逐字段判空即可；结构随版本演进时再立 DTO（同 EngineClient.getHistory 的取舍）。
 */
@RestController
@RequestMapping("/api/billing")
public class BillingController {

    private final BillingService billing;

    public BillingController(BillingService billing) {
        this.billing = billing;
    }

    private void checkContract(String v) {
        if (!"1".equals(v)) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST,
                    "X-Contract-Version must be 1, got " + v);
        }
    }

    private static String str(Object o, String dflt) {
        return o == null ? dflt : String.valueOf(o);
    }

    /** 收一笔用量：{threadId, preset, model, inputTokens, outputTokens}。 */
    @PostMapping("/usage")
    public Map<String, Object> record(
            @RequestHeader(value = "X-Contract-Version", required = false) String version,
            @RequestBody Map<String, Object> body) {
        checkContract(version);
        int in = body.get("inputTokens") instanceof Number n ? n.intValue() : 0;
        int out = body.get("outputTokens") instanceof Number n ? n.intValue() : 0;
        return billing.recordUsage(str(body.get("threadId"), ""), str(body.get("preset"), "opsintel"),
                str(body.get("model"), "unknown"), in, out);
    }

    /** 最近流水（管理端账单页）。 */
    @GetMapping("/usage")
    public List<Map<String, Object>> recent(@RequestParam(defaultValue = "50") int limit) {
        return billing.recent(limit);
    }

    /** 汇总（一页数字表的"单任务成本"腿）。 */
    @GetMapping("/summary")
    public Map<String, Object> summary() {
        return billing.summary();
    }
}
