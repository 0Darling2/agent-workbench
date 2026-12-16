package com.opsintel.platform.engine;

import java.util.Base64;
import java.util.List;
import java.util.Map;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.ParameterizedTypeReference;
import org.springframework.http.MediaType;
import org.springframework.http.codec.ServerSentEvent;
import org.springframework.stereotype.Component;
import org.springframework.web.reactive.function.client.WebClient;

import com.fasterxml.jackson.databind.JsonNode;

import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

/**
 * engine 客户端（阶段 1 / G1）：platform 与 Python engine 之间的"双向 REST + SSE"契约的 Java 侧实现。
 * 职责：1) 没有 thread 时先建 thread；2) 发起流式 run 并把 SSE 事件原样透传。
 * 为什么透传不解析：G1 只验证"流不断、工具能调、checkpoint 落库"；
 *   token 级计费/审计过滤器是阶段 7 的事，现在解析反而引入不必要的耦合。
 * 契约参照：langgraph server 的 POST /threads 与 POST /threads/{id}/runs/stream（stream_mode=messages）。
 *教材仓库参照：app/agents/mcp/documentation.py 的"单点故障不阻塞"思想在这里体现为超时/错误后续阶段加 resilience4j。
 */
@Component
public class EngineClient {

    private final WebClient webClient;

    public EngineClient(@Value("${engine.base-url}") String baseUrl) {
        // baseUrl 走配置而非写死：换环境（docker/云）只改 application.yml
        this.webClient = WebClient.builder().baseUrl(baseUrl).build();
    }

    /** 建会话 thread：LangGraph 的 checkpoint 以 thread_id 为键，所以"会话"必须先有 id。
     *  metadata 带上身份与 preset（门户会话历史页签要靠它显示"谁的哪个 agent"，裁决 m09369）；
     *  旧会话 metadata 为空，界面显示占位符即可，不影响续聊。 */
    public Mono<String> createThread(String userId, String preset) {
        return webClient.post()
                .uri("/threads")
                .contentType(MediaType.APPLICATION_JSON)
                .bodyValue(Map.of("metadata", Map.of(
                        "user_id", userId,
                        "preset", preset != null && !preset.isBlank() ? preset : "opsintel")))
                .retrieve()
                .bodyToMono(JsonNode.class)
                .map(node -> node.get("thread_id").asText());
    }

    /**
     * 流式对话：返回 SSE 事件流（每个事件是一段模型输出/工具事件）。
     * stream_mode=messages：要 token 级增量而不是整图状态快照，前端才能打字机效果。
     * assistant_id=preset（阶段5）：对应 engine/langgraph.json 里注册的 graph 名
     *   （opsintel 运营分析 / research 深研 / audit 只读审计）；空则回落 opsintel。
     *   切换是**会话级**的：同一 thread 换 assistant_id 即换 agent，记忆按 (user,preset) 命名空间不串。
     * E4 认证注入：config.configurable.user_id 把 platform 决定的身份传进 graph 运行配置，
     *   engine 工具经 RunnableConfig 读取（模型不得自填身份，越权防线）。
     * 阶段5 模型 override：config.configurable.model（L1 通知+计费，风险可逆不走 L2 审批），
     *   engine 的 model_resilience 把它插到 fallback 链首。
     */
    public Flux<ServerSentEvent<String>> streamChat(String threadId, String message, String userId,
                                                    String preset, String model) {
        // configurable 用 HashMap 而非 Map.of：model 可为 null（Map.of 不接受 null 值）
        Map<String, Object> configurable = new java.util.HashMap<>();
        configurable.put("user_id", userId);
        configurable.put("preset", preset != null ? preset : "opsintel");
        if (model != null && !model.isBlank()) {
            configurable.put("model", model);
        }
        Map<String, Object> body = Map.of(
                "assistant_id", preset != null && !preset.isBlank() ? preset : "opsintel",
                "input", Map.of("messages", List.of(Map.of("role", "user", "content", message))),
                "stream_mode", "messages",
                "config", Map.of("configurable", configurable));
        return webClient.post()
                .uri("/threads/{id}/runs/stream", threadId)
                .contentType(MediaType.APPLICATION_JSON)
                .accept(MediaType.TEXT_EVENT_STREAM)
                .bodyValue(body)
                .retrieve()
                .bodyToFlux(new ParameterizedTypeReference<ServerSentEvent<String>>() {});
    }

    /**
     * preset 注册中心视图（阶段5 / G5）：代理 engine 的 /internal/presets。
     * 为什么代理而不自己存一份：preset 决定 agent 怎么建（工具面/模型链），权威源在 engine；
     *   platform 存副本会漂移。前端/演示脚本经 platform 拿列表（红线：engine 不对外）。
     */
    public Mono<JsonNode> getPresets() {
        return webClient.get()
                .uri("/internal/presets")
                .retrieve()
                .bodyToMono(JsonNode.class);
    }

    /**
     * 拉会话历史：engine 的 checkpoint 快照列表（G1 断言 3 重启恢复验收的数据源）。
     * 返回原始 JsonNode 不建 DTO：历史结构随 langgraph 版本演进，G1 只断言内容存在，
     * 阶段 3 前端需要稳定结构时再立契约 DTO + 契约测试。
     */
    public Mono<JsonNode> getHistory(String threadId) {
        return webClient.get()
                .uri("/threads/{id}/history", threadId)
                .retrieve()
                .bodyToMono(JsonNode.class);
    }

    /**
     * 文档入库（阶段 2 / G2；阶段 8 改转发原始字节）：把 platform 收到的上传转给 engine 内部 RAG 入库链。
     * 契约②：带 X-Contract-Version=1；engine 侧版本不符会 400，宁可显式失败不静默错配。
     * 阶段 8 起 content 字段换 content_b64（原始字节 base64）：解析判型在 engine（extract.py 按 magic bytes），
     *   platform 不碰字节语义——Java 侧解析要拖 Apache POI 全家桶，Python 生态轻量成熟，能力归 engine。
     *   契约加"可选字段"不升版本：老调用方（评测脚本）只传 content 照常工作，向后兼容演进。
     * 隔离三元组由 platform 声明（JWT 上线后 userId 从令牌来），engine 只负责执行。
     * rebuild：批量重建开关——true 单篇即时重建 BM25；false 只写 Chroma，批末调 rebuildIndex() 一次。
     */
    public Mono<JsonNode> ingestDocument(String userId, String threadId, String documentId,
                                         String filename, byte[] rawBytes, boolean rebuild) {
        return webClient.post()
                .uri("/internal/rag/ingest")
                .contentType(MediaType.APPLICATION_JSON)
                .header("X-Contract-Version", "1")
                .bodyValue(Map.of(
                        "user_id", userId, "thread_id", threadId,
                        "document_id", documentId, "filename", filename,
                        "content_b64", Base64.getEncoder().encodeToString(rawBytes),
                        "rebuild", rebuild))
                .retrieve()
                .bodyToMono(JsonNode.class);
    }

    /**
     * 批末统一重建 BM25（批量上传 rebuild=false 结束后调一次）：把 N 次全量重建压成 1 次（O(N²)→O(N)）。
     * 为什么需要：BM25 的 IDF 是全局统计，逐篇入库会逐篇全量重建；批量场景攒到批末重建一次即可。
     */
    public Mono<JsonNode> rebuildIndex() {
        return webClient.post()
                .uri("/internal/rag/rebuild")
                .header("X-Contract-Version", "1")
                .retrieve()
                .bodyToMono(JsonNode.class);
    }

    /**
     * 某用户的文档清单（门户「我的文档」页签，裁决 m09369）：代理 engine /internal/rag/documents。
     * 为什么放 engine 权威：文档 chunk 真身在 Chroma（engine 进程内嵌），platform 库没有文档表；
     *   存副本会漂移（与 presets 代理同款理由）。隔离在 engine 侧按 user 腿过滤，platform 只传身份。
     */
    public Mono<JsonNode> listDocuments(String userId) {
        return webClient.get()
                .uri(uriBuilder -> uriBuilder.path("/internal/rag/documents")
                        .queryParam("user_id", userId).build())
                .header("X-Contract-Version", "1")
                .retrieve()
                .bodyToMono(JsonNode.class);
    }

    /**
     * 会话列表（门户「会话历史」页签，裁决 m09369）：langgraph server 的 POST /threads/search。
     * 只传 limit：metadata/values 全量拉回太重，界面只要 id+时间+metadata（owner/preset）。
     * 返回原始 JsonNode：threads 结构随 langgraph 版本演进，不立 DTO（与 getHistory 同哲学）。
     */
    public Mono<JsonNode> searchThreads(int limit) {
        return webClient.post()
                .uri("/threads/search")
                .contentType(MediaType.APPLICATION_JSON)
                .bodyValue(Map.of("limit", limit))
                .retrieve()
                .bodyToMono(JsonNode.class);
    }
}
