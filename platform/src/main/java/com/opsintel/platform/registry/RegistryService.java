package com.opsintel.platform.registry;

import java.util.HashMap;
import java.util.List;
import java.util.Map;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.ai.tool.ToolCallback;
import org.springframework.ai.tool.ToolCallbackProvider;
import org.springframework.ai.tool.method.MethodToolCallbackProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.reactive.function.client.WebClient;

import com.opsintel.platform.business.BusinessTools;
import com.opsintel.platform.business.TicketTools;

import io.modelcontextprotocol.server.McpServerFeatures.SyncToolSpecification;
import io.modelcontextprotocol.server.McpSyncServer;
import jakarta.annotation.PostConstruct;
import reactor.core.publisher.Mono;

/**
 * 工具注册中心服务（阶段 3 / G3，G3 断言3 的核心）。
 *
 * 职责：tool_registry 表 ↔ MCP server 实际工具面 的双向同步 + 启停传播。
 * 为什么注册中心能"同步消失"：McpSyncServer 支持运行时 addTool/removeTool + notifyToolsListChanged，
 *   停用即从 MCP 工具面摘除（不是只标记 disabled 让调用失败），engine 重拉后工具面真的少一个。
 * 传播链：toggle → 改库 → 增删 MCP 工具 → 通知 list_changed → 推送 engine /internal/registry/reload
 *   → engine 重拉 MCP 工具面 + 刷新动态过滤集合 → 下一次模型调用工具面即更新。
 *
 * 数据归属红线：注册元数据落 platform 库；engine 只是消费者，不持有注册表。
 */
@Service
public class RegistryService {

    private static final Logger log = LoggerFactory.getLogger(RegistryService.class);

    private final JdbcTemplate jdbc;
    private final McpSyncServer mcpServer;
    private final WebClient engineClient;
    // 预构建每个工具的 MCP spec：启用时 addTool 要用它（从 @Tool 方法生成，与启动注册同源）
    private final Map<String, SyncToolSpecification> specs = new HashMap<>();

    public RegistryService(JdbcTemplate jdbc, McpSyncServer mcpServer, TicketTools ticketTools,
                           BusinessTools businessTools,
                           @Value("${engine.base-url}") String engineBaseUrl) {
        this.jdbc = jdbc;
        this.mcpServer = mcpServer;
        this.engineClient = WebClient.builder().baseUrl(engineBaseUrl).build();
        // 预构建工单域 + 业务分析域全部工具的 spec（启用时 addTool 要用，与启动注册同源）
        ToolCallbackProvider ticketProvider =
                MethodToolCallbackProvider.builder().toolObjects(ticketTools).build();
        ToolCallbackProvider businessProvider =
                MethodToolCallbackProvider.builder().toolObjects(businessTools).build();
        for (ToolCallbackProvider provider : List.of(ticketProvider, businessProvider)) {
            for (ToolCallback cb : provider.getToolCallbacks()) {
                String name = cb.getToolDefinition().name();
                specs.put(name, org.springframework.ai.mcp.McpToolUtils.toSyncToolSpecification(cb));
            }
        }
    }

    /** 启动同步：autoconfig 已把三个工具全注册进 MCP；这里把库里 disabled 的摘掉，
     *  保证重启后工具面与注册表一致（否则重启会"复活"被停用的工具）。 */
    @PostConstruct
    public void syncAtStartup() {
        for (Map<String, Object> row : jdbc.queryForList("SELECT tool_name, enabled FROM tool_registry")) {
            if (Boolean.FALSE.equals(row.get("enabled"))) {
                String name = (String) row.get("tool_name");
                if (isExposed(name)) {
                    mcpServer.removeTool(name);
                    log.info("启动同步：摘除已停用工具 {}", name);
                }
            }
        }
    }

    /** 启停某工具（G3 断言3 的触发点）。幂等：目标态与当前 MCP 面一致则不重复增删。 */
    @Transactional
    public Map<String, Object> toggle(String toolName, boolean enabled) {
        int updated = jdbc.update("UPDATE tool_registry SET enabled=?, updated_at=now() WHERE tool_name=?",
                enabled, toolName);
        if (updated == 0) {
            throw new IllegalArgumentException("工具未注册: " + toolName);
        }
        boolean exposed = isExposed(toolName);
        if (enabled && !exposed) {
            mcpServer.addTool(specs.get(toolName));
        } else if (!enabled && exposed) {
            mcpServer.removeTool(toolName);
        }
        mcpServer.notifyToolsListChanged();
        pushEngineReload();
        return Map.of("tool_name", toolName, "enabled", enabled);
    }

    /** 列注册表（前端/面试演示工具面元数据 + 启停状态）。 */
    public List<Map<String, Object>> list() {
        return jdbc.queryForList(
                "SELECT tool_name, version, description, required_level, enabled, updated_at"
                        + " FROM tool_registry ORDER BY tool_name");
    }

    /** 当前 MCP 实际暴露的工具名集合（与注册表 enabled 可能短暂不一致，以 MCP 面为准）。 */
    public List<String> exposedTools() {
        return mcpServer.listTools().stream().map(t -> t.name()).toList();
    }

    private boolean isExposed(String toolName) {
        return mcpServer.listTools().stream().anyMatch(t -> t.name().equals(toolName));
    }

    /** 推送 engine 重拉工具面。fire-and-forget：engine 没起也不该阻塞审批/启停主流程，
     *  失败只记日志（engine 下次启动或手动 reload 仍会拉到最新面）。 */
    private void pushEngineReload() {
        engineClient.post().uri("/internal/registry/reload")
                .retrieve().bodyToMono(String.class)
                .onErrorResume(e -> {
                    log.warn("推送 engine reload 失败（engine 可能未起）: {}", e.getMessage());
                    return Mono.just("push-failed");
                })
                .subscribe();
    }
}