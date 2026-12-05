# wiki/08 · 阶段 4 双侧容错（G4）

> 门禁 G4：故障注入前后**成功率 / P95 数字表** + 两侧容错**各独立演示** + 解释**分工理由**。
> 验收脚本 `scripts/g4_fault_injection.py`（经 `scripts/run-g4.ps1` 跑），最近一次 **G4 PASS（10/10）**，
> 报告 `eval/reports/g4-fault-20261206-004057.json`。

## 0. 容错分工红线（为什么两侧用不同机制）——面试承重

| 故障域 | 归属 | 机制 | 为什么 |
|---|---|---|---|
| 业务 DB / 慢查询 | **Java platform** | Resilience4j 熔断 + 舱壁（**不挂重试**） | DB 挂掉多为**持久性**故障，重试只是空转放大负载；熔断快速失败 + 舱壁隔离才止损 |
| 模型 API（限流/超时/单模型不可用） | **Python engine** | middleware fallback 链 + 重试退避 | 模型故障多为**瞬时**，重试或换一个模型即可自愈，不必熔断 |

一句话：**持久故障快速失败（熔断），瞬时故障重试自愈（fallback）**。两侧不统一机制，是按故障性质分工，不是图省事。

## 1. 链路图

```
业务侧（Java，经 engine MCP 客户端调 query_value）
  harness ──POST /api/debug/fault{mode}──▶ FaultInjector.set(NONE/DB_DOWN/SLOW)
  harness ──call_mcp_tool("query_value")─▶ platform /mcp ─▶ BusinessTools.@Tool
                                                              │ guardQuery(Supplier)
                                                              ▼
                                              BusinessQueryService.@CircuitBreaker+@Bulkhead
                                                              │ 方法首行 fault.guard()
                                          NONE→放行查库 / DB_DOWN→抛BusinessDbException / SLOW→sleep
                                                              ▼
                              失败率≥50% 或 慢调用率≥50% → 熔断 OPEN → 后续 CallNotPermittedException
                                                              ▼
                              guardQuery 捕获 → 结构化错误 JSON {status:ERROR,error:CIRCUIT_OPEN/...}

模型侧（Python，经 platform /api/chat 真实 agent 链）
  harness ──POST engine /internal/debug/model-fault{mode}──▶ model_resilience.set_fault
  harness ──/api/chat──▶ agent 模型调用 ─▶ @wrap_model_call model_resilience（async）
                          none→试 qwen-plus / primary_down→跳过主模型，试 qwen-flash（→deepseek 若 key 已填）
                          每模型最多 2 次，重试前退避 2s/4s；成功记 lastModel，失败 fallback_events++
```

## 2. 业务侧实现（Java Resilience4j）

- `platform/.../business/FaultInjector.java`：`@Component`，`enum Mode{NONE,DB_DOWN,SLOW}`，`AtomicReference<Mode>` + `volatile slowMs`；`guard()` 在 DB_DOWN 抛 `BusinessDbException`、SLOW `Thread.sleep(slowMs)`、NONE 放行。**模拟故障开关，不真杀共享 PG**（用户裁决 m03700）。
- `platform/.../business/BusinessDbException.java`：`extends RuntimeException`，被熔断器 `recordExceptions` 收录。
- `platform/.../business/BusinessQueryService.java`：9 个公开 DB 方法（resolveWarehouse/resolveSku/currentValue/trend/turnover/ranking/share/compare/safetyDefault）全挂 `@CircuitBreaker(name="businessDb")` + `@Bulkhead(name="businessDb")`，方法体首行 `fault.guard()`。
- `platform/.../business/BusinessTools.java`：7 个 `@Tool` 体用 `guardQuery(Supplier<String>)` 包裹，捕获 `CallNotPermittedException→CIRCUIT_OPEN` / `BulkheadFullException→BULKHEAD_FULL` / `BusinessDbException→BUSINESS_DB_DOWN`，`errorJson()` 手拼结构化错误（**不抛栈给模型**）。
- `platform/.../web/DebugController.java`：`POST /api/debug/fault{mode,slowMs}` 切换故障；`GET /api/debug/fault` 从 `CircuitBreakerRegistry.circuitBreaker("businessDb")` 回读真实态（circuitState/failureRate/slowCallRate/失败数/慢调用数）。
- `application.yml` 关键阈值：`slidingWindowType=COUNT_BASED, slidingWindowSize=10, minimumNumberOfCalls=5, failureRateThreshold=50, slowCallRateThreshold=50, slowCallDurationThreshold=1000ms, waitDurationInOpenState=5s, permittedNumberOfCallsInHalfOpenState=3, automaticTransitionFromOpenToHalfOpenEnabled=true`；舱壁 `maxConcurrentCalls=10, maxWaitDuration=0ms`。

## 3. 模型侧实现（Python middleware）

- `engine/app/middleware/model_resilience.py`：**async** `@wrap_model_call model_resilience(request, handler)`。
  - fallback 链 `_build_models()`：`qwen-plus`（MODEL_NAME）→ `qwen-flash`（MODEL_FALLBACK，同百炼 key）→ `deepseek-chat`（仅 DEEPSEEK_API_KEY 非占位时加入）。`ChatOpenAI(temperature=0, timeout=30, max_retries=0)`（重试交中间件，避免双重试）。
  - `primary_down` 故障跳过 idx0 主模型（`fallback_events++`），逐模型试 2 次 `await handler(request.override(model=model))`，**重试前 `await asyncio.sleep(2.0*attempt)` 退避**（429 立即重试无益）；成功记 `last_model`，整链失败抛 last_err。
  - `set_fault()/status()` 模块级开关 + 观测（lastModel/fallbackEvents/chain/attempts），调试端点写、模型调用读。
- `engine/app/agent.py`：`middleware=[model_resilience, filter_disabled_tools, ToolRetryMiddleware(max_retries=1, tools=_RETRYABLE_TOOLS), ToolErrorMiddleware(on_error=_tool_error_message)]`。`_RETRYABLE_TOOLS`=10 个只读工具（search_docs+7 query+get/list_tickets）；**create_ticket 是 mutating，不自动重试**（surface failure 让 agent 查状态，参照教材仓库retry_and_error.py）。
- `engine/app/main.py`：`POST /internal/debug/model-fault{mode}` + `GET /internal/debug/model-status`。

## 4. G4 数字表（真数据，g4-fault-20261206-004057.json）

### 4.1 业务侧（每阶段 12 次 query_value）

| 阶段 | mode | 成功率 | P95(ms) | 熔断态 | failRate | slowRate | 错误分布 |
|---|---|---|---|---|---|---|---|
| normal | NONE | 1.00 | 110.3 | CLOSED | 0 | 0 | — |
| DB_DOWN | DB_DOWN | **0.00** | 115.0 | **OPEN** | 50 | 0 | BUSINESS_DB_DOWN×5, CIRCUIT_OPEN×7 |
| recover-1 | NONE | 1.00 | 104.8 | CLOSED | 0 | 0 | — |
| SLOW | SLOW | 0.08 | **4113.7** | **OPEN** | 0 | 50 | CIRCUIT_OPEN×11 |
| recover-2 | NONE | 1.00 | 93.0 | CLOSED | 0 | 0 | — |

读法：DB_DOWN 前 5 次真失败（BUSINESS_DB_DOWN）把失败率推到 50%→熔断 OPEN，后 7 次**快速失败**（CIRCUIT_OPEN，P95 仍 115ms 没被拖死）；SLOW 慢调用（>1000ms）把慢调用率推到 50%→OPEN，P95 飙到 4114ms 正是慢调用证据；恢复阶段等 6s（>waitDurationInOpenState 5s）让 OPEN→HALF_OPEN→CLOSED，成功率回 1.00。

### 4.2 模型侧（每阶段 3 次真实 agent 链问"华东仓 SKU-001 库存"，真值 331）

| 阶段 | mode | 成功率 | P95(ms) | 用了哪个模型 | fallbackEvents |
|---|---|---|---|---|---|
| normal | none | 1.00 | 3266.9 | qwen-plus | 0 |
| primary_down | primary_down | **1.00** | **2225.4** | **qwen-flash** | 6 |
| recover | none | 1.00 | 3234.0 | qwen-plus | 0 |

读法：主模型"挂"（primary_down 模拟）时 agent **仍 100% 答对**，自动换 qwen-flash；且 P95 反而更低（2225<3267ms，flash 是轻量快速档）。故障解除回主模型。fallbackEvents=6=3 chat×2 模型调用（每次跳过主模型记 1）。

## 5. 承重决策

1. **业务侧不挂 @Retry**：DB 故障多持久性，重试空转放大负载；熔断快速失败 + 舱壁隔离才对。（retry 配置留着但业务方法不挂注解。）
2. **模型侧 async middleware**：agent 走异步执行路径，`wrap_model_call` 必须 `async def` + `await handler(...)`；同步 def 会拿到协程而非结果（G4 首跑模型侧全失败根因）。
3. **模拟故障开关，不真杀共享 PG**：platform/engine 共用一个 PG 实例，真杀会连带 engine checkpoint；用 FaultInjector 在业务方法入口注入，干净可复现（用户裁决 m03700）。
4. **qwen-turbo → qwen-flash**：本账号 qwen-turbo 隔离单调用即 429（配额未开通）、qwen-turbo-latest 403；实测 qwen-flash/qwen-max/qwen-plus-latest 可用，选 qwen-flash（轻量档，与 turbo 同定位）。属账号可用性强制的技术替换，非设计偏好。
5. **结构化错误而非抛栈**：BusinessTools 把熔断/DB 故障转成 `{status:ERROR,error:CODE}` JSON 给模型，模型能读懂并如实告知用户，而不是收到一坨 Java 栈。

## 6. 踩坑（真错误）

1. **缺 spring-boot-starter-aop → 注解静默忽略**：`@CircuitBreaker/@Bulkhead` 靠 AspectJ 织入，pom 没 aop starter 时注解不生效，熔断恒 CLOSED、failRate=-1。加 `spring-boot-starter-aop` 后才织入。
2. **同步 wrap_model_call → 模型侧全失败**：见承重决策 2。
3. **恢复流量打太早**：harness 原把 6s 恢复等待放在 recover 阶段**之后**，熔断 OPEN 后需 5s 才转 HALF_OPEN，recover 调用紧跟 DB_DOWN 仍被快速失败。改为 recover 阶段**之前** sleep 6s。
4. **qwen-turbo 429/403 不可用**：隔离单调用即拒（256ms/178ms，非 QPS 突发），退避无效——是配额/开通问题不是限流。换 qwen-flash。
5. **PS5.1 .env GBK**：`run-engine.ps1` 读 .env 须 `-Encoding UTF8`，否则中文占位 mangling；DeepSeek 占位用 ASCII `sk-REPLACE_WITH_YOUR_DEEPSEEK_KEY` 双保险。

## 7. 复跑法

```powershell
# 双服务已起（阶段4代码）：scripts/run-platform.ps1 + scripts/run-engine.ps1（常驻后台 job）
powershell -ExecutionPolicy Bypass -File scripts/run-g4.ps1
# 输出业务5阶段+模型3阶段表 + 10条断言，报告落 eval/reports/g4-fault-<ts>.json
```

## 8. 边界 / 留后续

- **DeepSeek 末跳待用户填 key**：当前链 [qwen-plus, qwen-flash]（百炼内）。填 DEEPSEEK_API_KEY 后自动加 deepseek-chat 末跳，演示**跨平台**容错（整平台模型不可用仍自愈）——更强的 resilience 叙事。
- 舱壁（maxConcurrentCalls=10）已配但 G4 未单独做并发压测演示（故障注入聚焦熔断/慢调用/fallback）；如需可加并发 harness。
- 模型 429 退避已加（2s/4s），但本账号 qwen-flash 可用，primary_down 未触发真实 429；退避逻辑对真实限流生效。