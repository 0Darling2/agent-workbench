# engine 自定义 FastAPI 应用（阶段 2 起，阶段 3 / G3 加 registry 路由）。
# 职责：给 langgraph dev 挂内部 REST 面（RAG 路由 + 工具注册中心刷新/查询）。
#教材仓库参照：langgraph.json 的 http.app=./app/main.py:app 同款机制——
# langgraph 服务器把自己的 graph API 挂到这个 app 上，内部路由与 graph API 同端口共存。
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.mcp.registry import enabled_mcp_tools, refresh_enabled
from app.middleware.model_resilience import set_fault, status as model_status
from app.presets import describe_presets
from app.rag.api import router as rag_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 启动时拉一次 platform 的 MCP 暴露面，让工具过滤缓存与权威对齐。
    # 容错：platform 尚未起来时 refresh 内部已捕获异常、保留默认全启用，不阻断 engine 启动。
    await refresh_enabled()
    yield


app = FastAPI(title="OpsIntel engine internal API", lifespan=lifespan)
app.include_router(rag_router)


@app.post("/internal/registry/reload")
async def registry_reload():
    """platform 启停工具后推送此端点（RegistryService.pushEngineReload），engine 重拉暴露面。

    为什么是 POST 而非 GET：这是一次"刷新动作"（有副作用：改缓存），语义上用 POST。
    返回刷新后的启用集合，便于脚本/演示核对"停用即消失"。
    """
    enabled = await refresh_enabled()
    return {"enabled_mcp_tools": sorted(enabled)}


@app.get("/internal/tools")
async def internal_tools():
    """当前 engine 工具面快照：本地工具 + 已启用 MCP 工具。G3 断言3 的 engine 侧观测点。

    与 agent 中间件实际过滤用的 enabled_mcp_tools() 同源，保证"看到的"="模型能调的"。
    """
    return {
        "local_tools": ["search_docs"],   # E4：lookup_inventory 桩已退役，本地只剩进程内检索工具
        "enabled_mcp_tools": sorted(enabled_mcp_tools()),
    }


@app.post("/internal/debug/model-fault")
async def model_fault(body: dict):
    """阶段4 模型故障注入（仅开发期）：body {"mode":"primary_down"|"none"}。

    primary_down 让主模型每次必失败 → 触发 fallback 链（qwen-turbo / deepseek），
    演示"主模型挂了 agent 仍能用备选模型答题"。与 platform 的 /api/debug/fault（业务侧）对称，两侧各独立演示。
    """
    return set_fault(str(body.get("mode", "none")))


@app.get("/internal/debug/model-status")
async def model_fault_status():
    """回读模型容错观测：最近用的模型 / fallback 次数 / 链 / 逐次尝试（G4 模型侧证据）。"""
    return model_status()


@app.post("/internal/debug/sandbox-fault")
async def sandbox_fault(body: dict):
    """阶段6 沙箱故障注入（仅开发期）：body {"mode":"timeout"|"none"}。

    timeout 让沙箱跑死循环脚本 → 验证 30s 超时强杀真的生效、engine 自身不崩、返回结构化错误。
    G6 断言5 的证据来源：防护不能只写在文档里，要能当场演示。
    """
    from app.sandbox.runner import set_fault as set_sandbox_fault
    return set_sandbox_fault(str(body.get("mode", "none")))


@app.get("/internal/debug/sandbox-status")
async def sandbox_status():
    """回读沙箱防护参数（超时/产物大小上限/当前故障模式），供 harness 打印真实生效值。"""
    from app.sandbox.runner import status as sandbox_state
    return sandbox_state()


@app.get("/internal/presets")
async def internal_presets():
    """preset 注册中心的权威视图（阶段5 / G5）：四个 graph 的工具面/模型档位/skills/记忆命名空间/预算。

    为什么权威源在 engine：preset 决定的是 agent 怎么建（工具与模型链），只有 engine 知道真相；
    platform 的 /api/presets 代理本端点，避免两侧各存一份配置而漂移（单一事实来源）。
    """
    return {"presets": describe_presets()}


@app.get("/internal/subagents")
async def internal_subagents():
    """子代理派发观测（阶段5 / G5 证据）：最近派发记录（名字/成功/报告字符数/是否截断）。

    为什么需要：G5 要证明"批量活真的走了子代理"，而不是主代理自己硬做；
    派发日志是进程内事实，比从模型自由文本里猜更可靠。
    """
    from app.subagents.definitions import DESCRIPTIONS
    from app.subagents.task_tool import dispatch_log
    return {"available": DESCRIPTIONS, "dispatches": dispatch_log()}