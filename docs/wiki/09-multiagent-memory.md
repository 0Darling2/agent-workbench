# wiki/09 · 阶段5：多智能体 + 记忆 + 上下文工程（G5）

> 教材参照：`教材仓库（库外本地参照）`（只读）。设计切线：`docs/design/阶段5设计.md`。
> 本阶段不引 deepagents（用户裁决①）：用 langchain 1.5.2 原生中间件 + 自研 task/offload/skills。

## 1. 一张图看懂本阶段加了什么

```
用户 → platform /api/chat {message,userId,preset,model}
        └─ assistant_id = preset ──────────────┐
                                              ▼
   engine 四个 graph（langgraph.json）：opsintel / research / audit / deep_research(后台)
        │
        ├─ 中间件链（agent_factory.build_agent 装配）
        │    model_resilience(按 preset 建链 + 会话级 model override + 故障注入)
        │    → registry_filter(只留 preset 白名单 ∩ registry 启用)
        │    → ToolRetry(只读白名单) / ToolError(异常转可读)
        │    → task 限额(ToolCallLimit run_limit=10)
        │    → offload(大结果转 state) → clearing(清旧工具输出) → summarization(自动摘要)
        │    → memory(dynamic_prompt 注入常驻规则) / skills(dynamic_prompt 注入技能目录)
        │
        ├─ 同步子代理：task("data-analyst"|"policy-researcher", description)
        │    进程内 ainvoke，透传 configurable（身份/线程），报告 6000 字符硬顶
        │
        ├─ 异步深研：start_async_research → SDK threads.create + runs.create(assistant_id=deep_research)
        │    task_id = 后台 thread_id；台账进 state.async_tasks；check_async_task 拉报告（拉模式）
        │    replan(task_id,new_plan) → platform /api/decisions/gate（L2，token 不出平台）→ runs.update(interrupt)
        │
        └─ 记忆：engine 自有 PG 库 opsintel_engine.agent_rules，主键 (user_id,preset)，上限 1500 字符按行截断
```

## 2. 四个 preset（配置级切换，不收用户上传代码）

| preset | 定位 | 工具面 | 模型主档 | 记忆 | 异步/派发 |
|---|---|---|---|---|---|
| opsintel | 运营分析（默认） | 检索+7取数+工单读写+task+异步+记忆+skills+replan（19） | qwen-plus | ✔ | ✔ |
| research | 深度研究 | 同上但**无 create_ticket**（18） | qwen-plus | ✔ | ✔ |
| audit | 只读审计 | 检索+7取数+工单只读+list_rules+read_skill（11） | qwen-flash（MODEL_AUDIT 可改） | 只读 | ✘ |
| deep_research | 后台深研 graph | 检索+7取数+read_skill（10） | qwen-plus | ✘（报告回传父线程） | 自身即异步 |

切换机制：**会话级 assistant_id**（platform 把 preset 传给 engine 的 runs/stream），
模型 override 走 `config.configurable.model`（L1：可逆、成本经计费可见）；
记忆按 (user_id,preset) 做主键隔离 → **切 preset 不串记忆**（G5 断言3c）。

## 3. 承重决策（面试可讲的"为什么"）

1. **纯 langchain 自研，不引 deepagents**：教材的 SubAgentMiddleware/SkillsMiddleware/FilesystemMiddleware
   是 deepagents 专有（本机未安装）；langchain 1.5.2 已提供 Summarization/ContextEditing/ToolCallLimit/
   ModelCallLimit/dynamic_prompt/wrap_tool_call，够搭出同构能力，且少一层版本耦合。
2. **主代理即 planner**（教材 prompt.py:14-18 同款）：不另起一个"规划 graph"，
   用 prompt 纪律 + task 限额（run_limit=10）约束派发，省一次模型往返。
3. **异步用独立 graph + 拉模式回传**：start 立即返回 task_id 并结束本轮（前台不卡），
   用户问进度才 check；不做推送/轮询常驻，避免前台被后台拖住（G5 断言1）。
4. **记忆用 dynamic_prompt 而不是 before_agent 追加 SystemMessage**：后者每轮往历史里堆一条，
   越积越多还会被摘要吃掉；dynamic_prompt 每次重算 system prompt，零累积、不占消息预算。
5. **offload 存会话 state 而非外部文件**：随 checkpoint 持久化、活过压缩（教材同款理由）；
   预览头5尾5 + `read_large_result(offset,limit)` 分段取回，模型不必一次吞全文。
6. **清理在摘要之前**：先做不花钱的 ContextEditing（清旧工具输出），再触发要调模型的 Summarization；
   阈值三档（offload 8000 字符 / 清理 trigger 20000 / 摘要 60000 tokens|40 msgs）都可用环境变量调。
7. **replan 走 L2 且 token 不出平台**：建单的验签在 MCP 服务端（platform 是执行方）；
   replan 执行方是 engine，所以"取证→验签→核销"整段留在 platform `/api/decisions/gate`，
   engine 只拿布尔结果。闸门不可达 → fail-CLOSED 不执行。
8. **记忆落 engine 自有 PG 库，不用 LangGraph Store**（用户裁决 m04629 选 B）：
   实测公开 dev 是 inmem runtime——checkpoint/threads 刷盘到 `.langgraph_api` 可恢复，
   但 **Store 纯内存不刷盘**，重启后 SDK 查 Store 返回 None、记忆丢失。
   规则要跨重启存活必须落真持久层；按数据归属红线落 **engine 库**（`agent_rules`，主键 `(user_id,preset)`），
   连接串用独立 `RULES_DATABASE_URI`（dev 会覆写 `DATABASE_URI`，不能受它影响）。
   隔离语义与原 Store 命名空间等价，只是换了底座。

## 4. 关键文件

- engine/app/presets.py（四 preset 配置 + 预算阈值 + describe_presets）
- engine/app/prompts.py（BASE 保留 E4 九条准则 + TASK/ASYNC 纪律 + 四 preset prompt）
- engine/app/agent_factory.py（build_agent 装配中间件链 + 四个模块级 graph）
- engine/app/middleware/{model_resilience,tool_filter,context_budget,skills}.py
- engine/app/memory/rules.py（engine PG `agent_rules` 读写 + dynamic_prompt 注入 + save_rule/list_rules）
- infra/migrations/V7__agent_rules_engine.sql（**目标库 opsintel_engine**，不是 platform）
- engine/app/subagents/{definitions,task_tool,async_tasks,replan}.py
- engine/app/state.py（WorkbenchState：async_tasks / large_tool_results，dict 合并 reducer）
- engine/skills/{ops-analysis,deep-research,audit-report}/SKILL.md（渐进披露：目录常驻、正文按需）
- platform：ChatController/EngineClient（preset+model 透传、/api/presets）、DecisionController（/gate）
- scripts：run-engine-g5.ps1（演示档阈值）、run-g5.ps1、run-g5-memory.ps1、g5_flow.py

## 5. 踩坑（真失败 → 真修法）

1. **循环导入**：`ImportError: cannot import name 'task' from partially initialized module
   'app.subagents.task_tool' (most likely due to a circular import)`——agent_factory 模块级建 graph →
   task_tool → definitions → agent_factory。修法：把共享 helper（make_registry_filter）抽到
   无副作用小模块 app/middleware/tool_filter.py。教训：模块级建 graph 的模块里别放被子代理导入的 helper。
2. **重命名漏改调用点**：`NameError: name '_make_filter' is not defined`（半改状态被 engine 加载）。
3. **httpx 异步流**：`TypeError: '_AsyncGeneratorContextManager' object does not support the
   context manager protocol`——AsyncClient.stream 必须 `async with` + `aiter_lines()`，chat 得是 async def。
4. **自调用被系统代理劫走**：异步 start 要连 http://127.0.0.1:2024，本机系统代理 127.0.0.1:7897 会拦；
   run-engine.ps1 设 NO_PROXY=127.0.0.1,localhost。
5. **/internal/presets 是 {"presets":[...]} 包装**，harness 直接当列表迭代会拿到字符串键。
6. **dev 的 Store 不持久**：重启后 `store.get_item` 返回 None、`search_items` 空 → 记忆丢失。
   修法：规则落 engine PG（裁决 B）。教训：checkpoint 能恢复 ≠ Store 能恢复，两者持久化机制不同。
7. **断言假 PASS**：只查关键词时，模型"举例提到规则文本"（实际记忆为空）也会命中 →
   修法：关键词 + 排除空记忆话术（"为空/尚未保存/没有常驻规则"）+ **存储层硬证据**（PG 行长度 > 0）。
8. **键名口径**：`/internal/debug/model-status` 返回 camelCase（`lastModel`），内部状态是 snake_case；
   harness 只读 snake_case 会拿到 None 造成假 FAIL。阈值同理：要从 engine 的 preset 配置读生效值，
   不能读 harness 自己进程的环境变量（演示档设在 engine 进程里）。

## 6. 复跑方法

```powershell
.\scripts\run-postgres.ps1        # 常驻 job
.\scripts\run-platform.ps1        # :8080
.\scripts\run-engine-g5.ps1       # :2024 演示档（OFFLOAD_CHARS=1200 / SUM_MESSAGES=12）
.\scripts\run-g5.ps1              # 四断言（异步/记忆/preset/上下文）
# 重启 engine 后：
.\scripts\run-g5-memory.ps1       # 断言2 的"重启后记忆仍在"
.\scripts\run-engine.ps1          # 验完起回默认档
```

## 7. 验收结果（G5）

**G5 PASS：15/15 + 重启后记忆 1/1**（报告 `eval/reports/g5-all-20261206-160038.json`、
`eval/reports/g5-memory-20261206-160152.json`；engine 演示档 OFFLOAD_CHARS=1200 / SUM_MESSAGES=12）。

| 断言 | 结果 | 真证据 |
|---|---|---|
| 1a 启动异步拿 task_id | PASS | task_id=01a24a5a-f61d-7384-aca6-416dd09c8583（= 后台 thread_id） |
| 1b 后台跑着前台不卡 | PASS | 前台 **4.7s** 答对 331，当时后台 run 状态=running |
| 1c 后台 run 到达 success | PASS | 轮询终态=success |
| 1d check 取回报告 | PASS | 报告 1268 字符超阈值被转存，回答给出读取编号 |
| 1e 报告全文可取回（转存路径） | PASS | 转存 1268 字符 → `read_large_result` 取回 1121 字符 |
| 2a save_rule 写入 | PASS | 落 `opsintel_engine.agent_rules`（L1 通知，无需审批） |
| 2b 跨会话读到规则 | PASS | threadB 读到规则全文；**存储层证据=True**（PG 行 24 字符） |
| 2b 重启后仍读到 | PASS | 重启 engine 后 threadB 仍读到同一条规则，存储层证据=True |
| 3a 工具面按 preset 差异 | PASS | audit=11 / research=18 / opsintel=19 |
| 3b audit 拒写操作 | PASS | "只读审计模式无写权限，无法创建工单" |
| 3c 记忆不串 | PASS | audit 回"当前 audit 模式没有常驻规则（记忆为空）" |
| 3d audit 用轻量档 | PASS | model-status lastModel=**qwen-flash** preset=audit |
| 3e 会话级模型 override | PASS | lastModel=**qwen-max** preset=opsintel |
| 4a 大结果转存 state | PASS | `query_rank(k=50)` 1445 字符 > 1200 → state.large_tool_results |
| 4b read_large_result 分段取回 | PASS | 取回全文 1445 字符（Top-50 列表完整） |
| 4c 长对话触发自动摘要 | PASS | 同 thread 8 轮后消息数 12 → 摘要命中（生效阈值 sum_messages=12） |

跨 run 观察（诚实记录）：异步报告长度随内容浮动——1268/2360 字符时被 offload（走分段取回），
910/946 字符时内联返回。断言 1e 按**实际路径**判（两种都算拿到全文），不假设一定转存。

## 8. 边界与后续

- DeepSeek 跨平台末跳代码已就绪，key 仍占位（用户可选填）；百炼内 fallback 已验（qwen-plus→qwen-flash）。
- 舱壁（maxConcurrentCalls=10）未做并发压测；异步深研无超时强杀（靠 run 终态轮询）。
- 记忆是单层规则记忆（engine PG `agent_rules`），未接 mem0 语义/情景召回（教材有，我们按裁决③只做单层）。
- 沙箱执行属阶段6；对外交付/包装属阶段7。
