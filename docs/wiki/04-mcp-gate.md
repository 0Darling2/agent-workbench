# 04 · 阶段 3：MCP 业务工具 + Decision Gate 审批 + 工具注册中心（G3）

> 所属阶段：3 / G3。教材参照：教材仓库 `app/agents/mcp/documentation.py:10-17`（MCP 挂载）、
> `app/agents/middleware/`（韧性）。本阶段把"Java 业务系统作为 MCP 工具源"真正落地。
> 用户裁决（m02211）：① 审批 token = 平台盖章 HMAC 一次性通行证；② 业务只做工单域。

## 1. 这一阶段交付了什么（一句话）

engine 的 agent 现在能经 **MCP streamable HTTP** 调到 platform（Java）里的工单工具；
其中写操作 `create_ticket` 被 **Decision Gate** 拦住——必须人工批准、平台签发一次性 HMAC 通行证才能建单；
**工具注册中心**能运行时启停工具，停用后 engine 的模型可见工具面同步消失。

G3 验收：`scripts/g3-check.ps1` → **13/13 断言通过**（审批建单 5 + 绕审批必败 4 + 启停同步 4）。

## 2. 链路图（谁调谁）

```
模型(create_agent)
  └─ create_ticket 工具(engine/app/tools.py，async 包装)
       ├─ 首次(无 decision_id) ──MCP──> platform TicketTools.createTicket(approvalToken="")
       │                                   └─ ApprovalService.requestApproval → 台账 pending
       │                                   └─ 返回 {status:APPROVAL_REQUIRED, decision_id}
       ├─ 人工批准 ──REST──> POST /api/decisions/{id}/approve → 签发 HMAC token(台账 approved)
       └─ 重试(带 decision_id)
            ├─ fetch_approval_token ──REST──> GET /api/decisions/{id}/token (engine 后端取，token 不进模型)
            └─ call_mcp_tool(approvalToken=token) ──MCP──> TicketTools.createTicket
                 └─ ApprovalService.verifyAndConsume(验签+绑定+一次性核销) → TicketService.createTicket → ticket 表
```

读工具 `get_ticket`/`list_tickets`（L0）直接经 MCP 调，无审批。
本地工具 `search_docs`(RAG)/`lookup_inventory`(桩) 不走 MCP，永远在工具面里。

## 3. 承重决策与理由（面试可指着讲）

| 决策 | 理由 |
|---|---|
| 审批 token 用 HMAC 一次性通行证，不用 JWT | 不引新库；绑定工具名+参数摘要+过期+nonce，验签即拒/放；JWT 的无状态长效反而不适合"一次写操作一张票" |
| token 由 engine 后端取，不进模型上下文 | 防模型复述/泄漏/重放通行证；模型全程只见 decision_id |
| 申请审批在 platform 侧算参数摘要 | 参数刚进 MCP 边界就规范化算摘要，engine 无法绕过或伪造；申请/核销用同一份规范化结果 |
| 批准走 REST 不走 MCP | 批准是"人"的动作，不能暴露给模型当工具（否则模型自己批自己，Gate 形同虚设） |
| 工具启停走 REST + 推送 engine reload | 管理权在人/运维；中间件 wrap_model_call 逐次过滤工具面，停用即消失，无需重建 graph |
| 业务只做工单域，inventory 桩保留 | 用户裁决控范围；工单单表+状态机足以验"写操作+审批+事务"全链路，不铺大 |
| Spring AI 1.1.8 + Boot 3.5.16 | streamable HTTP 需 MCP Java SDK≥0.11；1.0.0 绑 SDK 0.10.0 只有旧 SSE，不满足架构红线契约① |

## 4. 关键文件

**platform（Java，:8080，同 JVM 挂 MCP server /mcp）**
- `business/TicketTools.java` — @Tool 三件套；create_ticket 两段式（无 token 登记审批 / 有 token 验签建单）。
- `business/TicketService.java` — @Transactional 建单，单号 TK-<yyyyMMdd>-<4位序号>，状态 CHECK 约束兜底。
- `gate/ApprovalService.java` — computeArgsDigest(TreeMap+紧凑JSON+SHA-256)；requestApproval/approve/getToken/verifyAndConsume；HmacSHA256 + base64url，常数时间比较(MessageDigest.isEqual)。
- `gate/DecisionController.java` — /api/decisions 批准/拒绝/取令牌/列台账。
- `registry/RegistryService.java` — @PostConstruct 按库摘除 disabled；toggle 改库+MCP addTool/removeTool+notifyToolsListChanged+推送 engine reload。
- `registry/RegistryController.java` — /api/registry 列表/暴露面/启停。
- `config/McpConfig.java` — MethodToolCallbackProvider 注册 @Tool 到 MCP server。
- `infra/migrations/V3__ticket_gate.sql` — ticket / decision_ledger / tool_registry 三表 + 种子三工具。

**engine（Python，:2024）**
- `app/mcp/client.py` — MultiServerMCPClient(streamable_http)；call_mcp_tool(per-call session)；fetch_approval_token(httpx 后端取)。
- `app/mcp/registry.py` — 已启用 MCP 工具缓存；refresh_enabled 拉 platform /api/registry/exposed。
- `app/tools.py` — create_ticket/get_ticket/list_tickets async 包装（调 MCP）；search_docs/lookup_inventory 本地。
- `app/agent.py` — wrap_model_call 中间件 filter_disabled_tools 按启用集过滤工具面。
- `app/main.py` — /internal/registry/reload（platform 推送）+ /internal/tools（工具面快照）+ lifespan 启动刷新。

## 5. 踩坑（真炸过的）

1. **MCP 参数名 camelCase ≠ Python snake_case**（G3 首跑 1c FAIL 根因）：
   Spring AI @Tool 默认用 Java 形参名生成 schema property → `approvalToken`/`ticketNo`（驼峰）。
   engine 若传 `approval_token`/`ticket_no`，该参数被当 null → create_ticket 永远走"无 token"分支返回 APPROVAL_REQUIRED。
   修法：客户端照服务器 schema 的 property 名传参（tools.py 用 approvalToken/ticketNo）。
   教训：MCP 契约以 server schema 为准，跨语言别想当然套本语言命名习惯；先 list_tools 看 inputSchema 再写调用。
2. **V3 迁移"以为执行了"其实没落库**：platform 启动炸 `关系 "tool_registry" 不存在`。
   排查 `SELECT tablename FROM pg_tables` 发现只有 V2 的 eval 两表。补跑 V3 才建出三表。
   教训：迁移后必须查表确认，别信"✔"字样；BadSqlGrammarException 多半是表/列不存在而非 SQL 写错。
3. **重启 engine 才生效**：engine 跑 `--no-reload`（修重载死循环，wiki/01#8），改 tools.py 后必须手动重启，否则旧 bytecode 还在跑。

## 6. G3 复跑

```powershell
# 前置：PG/platform/engine 三常驻 job 在跑（run-postgres/run-platform/run-engine.ps1）
.\scripts\g3-check.ps1     # 预灌 .env → 跑 scripts/g3_flow.py → 13 断言 → G3 PASS
```

g3_flow.py 走 engine 真实工具层（create_ticket.ainvoke），不是直接打 REST——验的是"agent 调的那个工具"经 MCP 建单+审批闭环。
三组断言：① 审批建单(首次待审批→批准→同参重试 CREATED→可查→台账 used)；
② 绕审批必败(伪造签名/复用已核销/篡改参数批A做B，ticket 表零写入)；③ 启停同步(停用→platform 暴露面与 engine 工具面同步消失→恢复)。

## 7. 边界与下一步

- 身份三元组目前由调用方声明（评测/演示用）；阶段 3 起 platform 认证上下文注入是下一步（越权防线升级）。
- 工单状态机 open→assigned→closed 的流转工具（assign/close）尚未暴露，当前只验 create+read；阶段 4 韧性/交付时补。
- Decision Gate 当前 L2 写操作走人工批准；L1 通知（模型路由切换）与决策台账前端视图属阶段 5/7。

## 8. 核销/批准并发守卫（用户裁决"修" m03625，已修并验证）

> 原 bug：核销与批准都是 check-then-act（先 SELECT 判状态，再无条件 UPDATE），高并发下一次性被破坏。

### 8.1 病灶
- `verifyAndConsume`：SELECT 判 `status='approved' && used_at==null` 通过后，`UPDATE ... SET status='used' WHERE decision_id=?`（**无状态条件、不查影响行数**）。
  两个并发请求同时读到 approved/未核销 → 双双 UPDATE 成功 → **一张通行证核销两次（双花）**，建出两张工单。
- `approve`：SELECT 判 pending 后无条件 UPDATE → 两个并发批准双双签发通行证。

### 8.2 修法：原子 compare-and-set（条件 UPDATE + 查影响行数）
```java
// 核销：把"状态判定 + 核销"压进一条原子 UPDATE
int consumed = jdbc.update("UPDATE decision_ledger SET status='used', used_at=now()"
        + " WHERE decision_id=? AND status='approved' AND used_at IS NULL", decisionId);
if (consumed != 1) throw new SecurityException("通行证已被核销或状态已变更（防并发双花）");
// 批准：同理 WHERE decision_id=? AND status='pending'，approved!=1 即拒
```
- 原理：PG UPDATE 取行锁，WHERE 条件在拿锁后对**最新行版本**重判（READ COMMITTED）。
  并发下只有第一个抢到锁的 rows=1，其余拿锁时状态已变 → rows=0 → 抛异常拒绝。判定与写入不可分割。
- 为什么不用 SELECT FOR UPDATE：条件 UPDATE 更简，单条原子语句即够，无需显式锁 + 二次写。

### 8.3 验证（真证据）
- `scripts/concurrency_test.py`：批准 1 张 → 取 1 次 token → **5 个并发 create_ticket 共用同一 token** →
  恰好 1 个 CREATED（TK-20261205-0002），4 个被拒；ticket 表只多 1 行。无并发双花。
- G3 复跑仍 **13/13**（正常审批流/伪造/复用/篡改/启停全过），无回归。
- 注：测试遗留 TK-20261205-0001/0002/0003 为测试工单；decision_ledger append-only 审计保留。