package com.opsintel.platform.registry;

import java.util.List;
import java.util.Map;

import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * 工具注册中心 REST 面（阶段 3 / G3）。给运维/演示用的启停入口。
 *
 * 职责：列注册表、启停工具、查当前 MCP 实际暴露面。
 * 为什么启停走 REST 而不是 MCP：启停是"管理"动作，不该暴露给模型当工具（否则模型能自己启用被禁的工具，
 *   与 Decision Gate 同理——管理权在人/运维手里）。
 * G3 断言3 演示：POST /api/registry/create_ticket/enabled {enabled:false} → engine 工具面同步消失。
 */
@RestController
@RequestMapping("/api/registry")
public class RegistryController {

    private final RegistryService registry;

    public RegistryController(RegistryService registry) {
        this.registry = registry;
    }

    /** 列注册表元数据 + 启停状态。 */
    @GetMapping
    public List<Map<String, Object>> list() {
        return registry.list();
    }

    /** 当前 MCP 实际暴露的工具名（与注册表对照，验证"同步消失"）。 */
    @GetMapping("/exposed")
    public List<String> exposed() {
        return registry.exposedTools();
    }

    /** 启停工具：body {enabled:true/false}。触发 MCP 增删 + 推送 engine reload。 */
    @PostMapping("/{toolName}/enabled")
    public Map<String, Object> toggle(@PathVariable("toolName") String toolName,
                                      @RequestBody Map<String, Object> body) {
        boolean enabled = Boolean.parseBoolean(String.valueOf(body.getOrDefault("enabled", true)));
        return registry.toggle(toolName, enabled);
    }
}