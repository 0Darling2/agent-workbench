package com.opsintel.platform.config;

import org.springframework.ai.tool.ToolCallbackProvider;
import org.springframework.ai.tool.method.MethodToolCallbackProvider;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

import com.opsintel.platform.business.TicketTools;

/**
 * MCP server 工具注册配置（阶段 3 / G3）。
 *
 * 职责：把 TicketTools 的 @Tool 方法包装成 ToolCallbackProvider，交给 Spring AI 的
 *   ToolCallbackConverterAutoConfiguration 转成 SyncToolSpecification 注册进 McpSyncServer。
 * 为什么用 MethodToolCallbackProvider：它扫描对象上的 @Tool 注解自动生成 schema（参数名/类型/描述），
 *   不用手写 JSON Schema——模型看到的工具签名与 Java 方法签名永远一致，不会漂移。
 * 传输与端点在 application.yml 配（protocol=STREAMABLE, mcp-endpoint=/mcp），这里只管"有哪些工具"。
 * 启停动态性由 RegistryService 负责（它持有 McpSyncServer，按 tool_registry 增删工具）。
 */
@Configuration
public class McpConfig {

    @Bean
    public ToolCallbackProvider ticketToolCallbackProvider(TicketTools ticketTools) {
        return MethodToolCallbackProvider.builder().toolObjects(ticketTools).build();
    }
}