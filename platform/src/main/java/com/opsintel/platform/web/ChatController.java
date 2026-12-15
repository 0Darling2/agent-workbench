package com.opsintel.platform.web;

import org.springframework.http.MediaType;
import org.springframework.http.codec.ServerSentEvent;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import com.fasterxml.jackson.databind.JsonNode;
import com.opsintel.platform.engine.EngineClient;

import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

/**
 * 对话入口（阶段 1 / G1）：浏览器唯一接触的对话 API。
 * 职责：收 {threadId?, message} → 必要时建 thread → 把 engine 的 SSE 流代理出去。
 * 为什么 threadId 可选：首轮对话前端还没有会话 id；由 platform 代建并随流返回首事件前的约定后续阶段补。
 * 阶段 3 起这里会挂 auth(JWT) 与 Decision Gate 的审批回传端点；G1 先裸跑验证链路。
 */
@RestController
@RequestMapping("/api")
public class ChatController {

    private final EngineClient engine;

    public ChatController(EngineClient engine) {
        this.engine = engine;
    }

    /**
     * 请求体：threadId 为空表示新会话；userId 为认证身份（E4 注入，缺省演示用户）；
     * preset 为阶段5 的 agent 切换（opsintel/research/audit，空则默认运营分析）；
     * model 为会话级模型 override（L1，可空）。record 不可变，天然适合做 DTO。
     */
    public record ChatRequest(String threadId, String message, String userId, String preset, String model) {}

    @PostMapping(value = "/chat", produces = MediaType.TEXT_EVENT_STREAM_VALUE)
    public Flux<ServerSentEvent<String>> chat(@RequestBody ChatRequest request) {
        // E4 认证注入：身份由 platform 决定（当前从请求体取，阶段 3+ 换 JWT/会话），经 config 传给 engine，
        // 模型不得自填身份。缺省 u_ops_alice 仅为演示/兼容；评测 runner 按用例 input.user_id 显式传（越权题传 bob）。
        String userId = request.userId() != null ? request.userId() : "u_ops_alice";
        // 阶段5 agent 切换：preset → assistant_id（会话级，同一 thread 可换）；空则 opsintel。
        String preset = request.preset() != null && !request.preset().isBlank() ? request.preset() : "opsintel";
        // 先决定 thread（已有则直接用；新建时把身份/preset 写进 metadata 供会话历史页签展示），
        // 再 flatMapMany 接流：避免在响应式链里 block()
        Mono<String> threadId = request.threadId() != null
                ? Mono.just(request.threadId())
                : engine.createThread(userId, preset);
        // 流首事件 event:thread 把会话 id 告诉客户端：前端续聊、G1 重启恢复验收都靠它拿 id
        return threadId.flatMapMany(id -> Flux.concat(
                Flux.just(ServerSentEvent.<String>builder().event("thread").data(id).build()),
                engine.streamChat(id, request.message(), userId, preset, request.model())));
    }

    /**
     * 会话列表（门户「会话历史」页签，裁决 m09369）：代理 engine 的 /threads/search。
     * 为什么给 limit 夹到 [1,100]：界面没做分页，防一次拉全量把响应打爆；checkpoint 会越攒越多。
     */
    @GetMapping("/threads")
    public Mono<JsonNode> threads(@RequestParam(value = "limit", defaultValue = "30") int limit) {
        return engine.searchThreads(Math.min(Math.max(limit, 1), 100));
    }

    /**
     * preset 列表（阶段5 / G5）：代理 engine 的权威注册中心视图，供前端/演示脚本选择要切换的 agent。
     * 为什么经 platform：架构红线"engine 不对外"，浏览器只碰 :8080。
     */
    @GetMapping("/presets")
    public Mono<JsonNode> presets() {
        return engine.getPresets();
    }

    /**
     * 会话历史（阶段 1 / G1 断言 3 重启恢复验收用，阶段 3 起前端会话列表也复用）。
     * 透传 engine 的 /threads/{id}/history：checkpoint 快照列表，含每步 messages。
     * 为什么经 platform 而不让前端直连 engine：架构红线"engine 不对外"。
     */
    @GetMapping("/threads/{threadId}/history")
    public Mono<JsonNode> history(@PathVariable String threadId) {
        return engine.getHistory(threadId);
    }
}
