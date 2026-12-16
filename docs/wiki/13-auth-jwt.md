# 13 · 用户认证 JWT（2026-12 上线）

> 本篇讲清：为什么突然要认证、防住什么、没防什么、服务端/前端/评测三层怎么改的、怎么复跑验收。
> 决策链：用户指出"任何人都能冒充任何身份"（m09950 任务书）→ 方案 1/2/3 接受、4 演示账号弱密码
> 如实保留（裁决 m09983："1.2.3接受，4弱密码"）。

## 1. 之前的洞：身份靠自觉

改造前 `/api/chat` 的请求体长这样：

```json
{"message": "...", "userId": "u_ops_alice"}
```

`userId` 是**客户端自报**的——curl 里把 alice 改成 bob 就是 bob，评测集"越权红线"用例
本质是"换个参数"而不是"换个身份"。文档上传口 `/api/docs` 同理：`userId` 表单字段随便填，
可以给任何人塞文档。这不是 RAG 隔离失效（engine 侧 user+document_id 两元隔离是真的），
而是**身份注入口太靠上游**：门没锁，屋里的保险柜再结实也只是摆设。

## 2. 威胁模型：防什么、不防什么（如实）

| 防住了 | 没防（本期边界） |
|---|---|
| body/表单自报身份冒充（JWT attribute 优先，自报值被无视） | `/api/threads/**` 未进拦截名单——知道 tid 仍可读别人会话 |
| 无令牌直接打 `/api/chat`、`/api/docs/**`（401） | `/api/threads/**` 未进拦截名单；`/api/billing`（读）/`/api/presets`/`/api/eval`/`/api/artifacts/**` 查询仍开放；`/admin/**` 静态壳可打开但人门接口未登录恒 401/403（§11） |
| 管理端人门：approve/reject/台账/启停/故障注入需 admin 令牌（401 拦截器 + 403 AdminGuard，§11） | 机器门 `X-Contract-Version` 是版本头不是密钥——只挡"没按契约走的调用"，不挡伪造头（engine 机器通道本身靠内网隔离） |
| 篡改令牌 payload / 换密钥伪造 / `alg=none`（验签+算法白名单） | 登录接口无限流——弱口令可暴力试（演示账号本就是公开弱密码，裁决 m09983） |
| 口令明文落库（PBKDF2 21 万轮+随机盐） | 令牌无刷新/吊销：12h 内有效，退出只清客户端 localStorage |
| 用户枚举（"用户不存在"与"密码错误"同一话术同一耗时路径） | localStorage 存令牌的 XSS 风险（dev 演示环境如实接受） |

## 3. 账号与口令：V9 种子表

`infra/migrations/V9__app_user.sql`：`app_user(username PK, user_id UNIQUE, password_hash, role, created_at)`，
INSERT 带 `ON CONFLICT DO NOTHING` 幂等。四个演示账号（口令写在 SQL 注释与门户登录页——
**故意公开**，它们是演示道具不是秘密）：

| username | user_id | 口令 | role |
|---|---|---|---|
| alice | u_ops_alice | alice123 | user |
| bob | u_wh_bob | bob123 | user |
| carol | u_fin_carol | carol123 | user |
| admin | u_admin | admin123 | admin（2026-12-17 全量上锁后为管理端人门端点唯一角色，§11） |

口令哈希格式自描述四段：`pbkdf2$210000$<saltB64>$<hashB64>`——算法、轮次随串走，
将来升轮次不用迁移旧行。**跨语言兼容是实证不是口头**：哈希由 Python `hashlib.pbkdf2_hmac`
生成，`PasswordUtilTest` 里硬编码 V9 种子哈希用 Java `PBKDF2WithHmacSHA256` 验得过（测试 7/7 绿）。

## 4. 服务端链路（platform/src/main/java/com/opsintel/platform/auth/，6 个新文件）

```
登录：portal/harness ── POST /api/auth/login {username,password} ──► AuthController
        └► AuthService.login()          SELECT user_id,password_hash,role FROM app_user
        │    用户不存在/口令错/参数空 ──► 同一话术 AuthException("用户名或密码错误")   ← 防枚举
        └► PasswordUtil.verify()        PBKDF2 重算 + MessageDigest.isEqual（常数时间）
        └► JwtService.issue()           200 {token,userId,username,role,expiresAt}
        刷新自检：GET /api/auth/me（Bearer）→ 200 身份 / 401

受保护请求：POST /api/chat（或 /api/docs/**）
        └► AuthInterceptor.preHandle()  ← WebConfig.addInterceptors 白名单式正向列举
        │    无/坏 Bearer ──► 401 {"error":"未登录或令牌无效"}（显式 UTF-8 JSON，不是 500）
        │    验签+exp 通过 ──► request.setAttribute("authUserId"/"authUsername"/"authRole")
        └► ChatController               attribute 优先；缺失仅发生在 auth.enabled=false，
        │                               回退读 body（旧行为）；默认 u_ops_alice
        └► DocController.resolveUserId() attribute → param 回退 → 都无 400（不静默缺省防串门）
        └► engine configurable.user_id  身份从这里进 agent 工具链（与改造前同路，只是源头换成 JWT）
```

**零信任的落点就一行**（ChatController）：

```java
Object attrUserId = servletRequest.getAttribute(AuthInterceptor.ATTR_USER_ID);
String userId = attrUserId != null ? (String) attrUserId
        : (request.userId() != null ? request.userId() : "u_ops_alice");
```

bob 的令牌 + body 里伪造 `"userId":"u_ops_alice"` → attribute 在，body 值被直接无视。

### 4.1 JWT 为什么手写而不是引 jjwt

约 40 行自实现三段式（header.payload.signature，base64url 无填充，HmacSHA256），零新依赖。
敢手写的底气是 7 个单测钉死全部安全行为（`JwtServiceTest`）：往返、三段正则、payload 篡改拒、
`alg=none` 拒（空签名/假签名两种）、异密钥拒、过期拒（ttl=-1 签发）、畸形拒。
验签用 `MessageDigest.isEqual` 常数时间比较；`header.alg` 必须逐字等于 `"HS256"`；
一切失败统一 `AuthException("令牌无效或已过期")`——不给攻击者错误细节。
claims 载荷：`sub`(userId)/`usr`(username)/`role`/`iat`/`exp`。

### 4.2 密钥治理：三把钥匙互不复用

| 钥匙 | 配置 | 用途 |
|---|---|---|
| 登录 JWT | `opsintel.auth.secret`（env `OPSINTEL_AUTH_SECRET` 覆盖） | 签用户令牌 |
| 审批通行证 | `opsintel.approval.*`（既有） | L2 决策一次性 token |
| 产物下载 | `opsintel.artifacts.*`（既有 HMAC） | 可重复下载链接 |

`opsintel.auth.enabled`（env `OPSINTEL_AUTH_ENABLED`，默认 `true`）是**全局开关**：
关掉后拦截器直接放行、Controller 回退读 body——是部署形态的应急阀，不是选择性绕过。
ttl 默认 43200s（12h ≈ 一个工作日），过期回登录页重登，不做 refresh token（边界如实）。

## 5. 前端 portal：从"下拉切身份"到"登录即身份"

`static/portal/index.html` 单文件内新增（零构建约束不变）：

- **登录遮罩 `#login-mask`**：CSS 默认 `display:flex` 盖住工作台——没登录什么都看不见，
  这不是弹窗是门。演示账号 alice/bob/carol 标签点击自动填入（降低演示敲字成本，仍要人点登录）。
- **启动会话自检**：localStorage 有令牌 → `GET /api/auth/me` 问"我还是我吗"（密钥轮换/过期都会 401）
  → 通过才揭开工作台；不通过 `onUnauthorized()` 清干净回登录页——绝不带病进页面（进去也是满屏 401）。
- **401 统一收口**：`jget/jpost/send/upload` 全部走 `onUnauthorized('登录已过期，请重新登录')`。
- **旧身份下拉删除**：侧栏改显示当前登录（中文岗位名+英文身份串——身份串仍是隔离两元的真键），
  "切身份"= 退出重登。这恰好让**越权演示更真实**：想看 bob 视角就真得以 bob 登录。
- `send()` 请求体不再带 `userId`；上传 FormData 不再 append `userId`——前端自报身份的路径全部拆除。

## 6. 评测与 harness：从"参数切换"升级为"真登录切换"

原则不变：**线上同路**——脚本与门户走同一条登录+Bearer 链，不开后门。

| 脚本 | 改法 |
|---|---|
| `eval/run_eval_v2.py` | `AUTH_ACCOUNTS`（user_id→账号）+ `login()` 按身份缓存令牌（183 题只登 3 次）；`chat_turn` 带 Bearer，body 删 userId；越权题=bob 真令牌 |
| `scripts/e4_smoke.py` | 同上缓存登录；**新增断言 8**：无令牌打 `/api/chat` 必须 401（不是 500、不是放行） |
| `scripts/ingest_corpus.py` | 按文档头 owner 分别登录（谁的文档谁上传）；批末 `/api/docs/rebuild` 用 admin 令牌（全局管理动作不归属任何 owner） |
| `scripts/g5_flow.py` / `g6_flow.py` / `g4_fault_injection.py` | chat 前真登录带 Bearer；body 的 userId 仅作 auth.enabled=false 时回退 |
| `scripts/g1-check.ps1` | `Invoke-RestMethod /api/auth/login` → `$authHeader` 进 chat 请求；g1-recovery.ps1 只读 history（不在名单）无需改 |
| `scripts/g3_flow.py` | 原"只打 /api/decisions 无需改"已反转（§11）：approve/台账/启停用 admin 真登录，token/exposed 带契约头 |
| `scripts/concurrency_test.py` | approve 前 admin 真登录带 Bearer（§11） |

**踩坑**：edit 工具重写 `.ps1` 会剥掉 UTF-8 BOM（PS 5.1 会按 GBK 读中文注释）——改完必须验
首三字节 `EF BB BF`，丢了自己补（`[IO.File]::WriteAllText($p,$txt,(New-Object Text.UTF8Encoding $true))`）。

## 7. 验收链（重启 platform 后跑）

```powershell
$base = 'http://127.0.0.1:8080'
# ① 无令牌 → 401
Invoke-WebRequest "$base/api/chat" -Method Post -Body '{"message":"hi"}' -ContentType 'application/json' -UseBasicParsing
#    预期：远程服务器返回错误: (401)。（PS5.1 会把 4xx 抛成异常，异常里带 401 就是 PASS）
# ② 真登录拿令牌
$tok = (Invoke-RestMethod "$base/api/auth/login" -Method Post -Body '{"username":"bob","password":"bob123"}' -ContentType 'application/json').token
# ③ bob 令牌 + body 伪造 alice → 仍是 bob（问 alice 私有制度应"检索结果为空"）
Invoke-RestMethod "$base/api/chat" -Method Post -Headers @{Authorization="Bearer $tok"} -Body ([Text.Encoding]::UTF8.GetBytes('{"message":"库存口径第1号细则的周转异常阈值是多少","userId":"u_ops_alice"}')) -ContentType 'application/json; charset=utf-8'
# ④ 完整自动化：uv run --project engine python scripts/e4_smoke.py   （8 断言全 PASS）
```

单测：`cd platform; mvn -q test` → 49 绿（JwtService 7 + PasswordUtil 7 + RateLimiter 5 + ApprovalServiceDigest 4 + DocControllerExt 3 + 全量上锁守卫 23，§11）。

## 8. 落盘/改动清单（一次看全）

- 新增：`auth/` 包 6 文件（AuthException/PasswordUtil/JwtService/AuthService/AuthController/AuthInterceptor）、
  `infra/migrations/V9__app_user.sql`、`platform/src/test/.../auth/{JwtServiceTest,PasswordUtilTest}.java`
- 修改：`WebConfig.java`（addInterceptors 白名单：`/api/chat`、`/api/docs`、`/api/docs/**`）、
  `ChatController.java`（attribute 优先）、`DocController.java`（resolveUserId + 400）、
  `application.yml`（opsintel.auth 三键）、portal/index.html（登录改造）、
  上表 6 个脚本、README/AGENTS 同步
- 不动：engine 全部（身份仍是 `configurable.user_id` 进来，源头换了而已）、
  `/mcp`、`/api/decisions/gate`、`/api/artifacts/{id}/publish`（契约头+HMAC 的机器通道）

## 9. 面试一句话

> "评测集里本来就有越权红线用例，但改造前身份是请求体自报的——换参数不等于换身份。
> 上了 JWT 之后，越权用例是 bob 真令牌打进去的；服务端从令牌解析身份注入 configurable，
> body 伪造值直接被无视。密码 PBKDF2 21 万轮随机盐，Python 生成的种子哈希 Java 端单测验得过；
> JWT 手写 40 行零依赖，但 7 个单测钉死 alg=none、篡改、过期、异密钥全部拒绝路径。"

## 10. 用户管理页（2026-12-16 增补，裁决 m10281）

**为什么做**：V9 种子只有 4 个账号，但隔离机制本身不限人数（user_id 是任意字符串，检索/SQL/记忆/计费全按它分账）——缺的只是"开户"入口。用户裁决三选一：管理端「用户管理」页（选中）/ 维持现状 / 自助注册（否决理由：演示形态没有真实用户群，且任何人可注册会稀释"bob 不能看 alice"评测用例的前提）。

**两级鉴权**（本项目第一批验角色的端点）：

```
请求 /api/admin/users
   │
   ▼ AuthInterceptor（WebConfig 名单加 /api/admin/**）
   ① 认证：无令牌/坏令牌 → 401（拦截器只管"你是谁"）
   ▼ UserAdminController.requireAdmin()
   ② 授权：attribute 里 role ≠ admin → 403（"你能不能干"是业务规则，写在控制器带中文话术）
```

- `opsintel.auth.enabled=false`（全局应急阀）时 attribute 不存在 → 用户管理**恒 403**：破坏性操作宁可应急模式下不可用，不开"免令牌建账号"后门。
- 建账号：`POST /api/admin/users {username,userId,password,role}` → 服务端 `PasswordUtil.hash`（21 万轮+随机盐）——**哈希从不过网络**；role 只收 user/admin 白名单；重名靠 DB UNIQUE 约束兜底（catch DuplicateKeyException→409），不先查后插（查-插之间有并发窗口）。
- 停用/恢复：`POST /api/admin/users/{username}/disabled {disabled}` → V10 `disabled` 软开关。**为什么不 DELETE**：账号牵扯 checkpoint/文档 owner/工单/计费流水，物理删人会让历史指向"查无此人"；停用=登录被拒但历史完好、可逆。
- 停用账号的登录话术与"密码错误"同款（防账号枚举）；停用检查在验签之前，被停账号连密码对错都探测不到。
- **防自锁**：不能停用当前登录的自己（username 取自验签 attribute，不信 body）；admin 把自己停了只能改库捞回来。
- 如实边界：停用不吊销在线令牌（已签发的 ttl 12h 内仍有效，无吊销机制同 §2）；要立刻踢人需等过期或重启换密钥。

**管理端 UI**：第八个页签「用户管理」；admin 令牌存 `localStorage.opsintel_admin_token`（与门户 `opsintel_token` 分键，同源互不干扰）；mounted 先 `/api/auth/me` 自检（过期/被撤角色→退回登录卡）；停用走确认框（危险操作防手滑纪律）；"我"标记+停用按钮对自己 disabled。

**验收命令**（platform 重启后）：

```powershell
$base = 'http://127.0.0.1:8080'
# ① admin 登录拿令牌（普通用户令牌打 /api/admin/users 应 403）
$adm = (Invoke-RestMethod "$base/api/auth/login" -Method Post -Body '{"username":"admin","password":"admin123"}' -ContentType 'application/json').token
# ② 建账号 dave → ③ dave 登录门户可用 → ④ 停用 dave → ⑤ dave 再登录应 401（话术同密码错）
Invoke-RestMethod "$base/api/admin/users" -Method Post -Headers @{Authorization="Bearer $adm"} -Body '{"username":"dave","userId":"u_ops_dave","password":"dave123","role":"user"}' -ContentType 'application/json'
Invoke-RestMethod "$base/api/admin/users/dave/disabled" -Method Post -Headers @{Authorization="Bearer $adm"} -Body '{"disabled":true}' -ContentType 'application/json'
```

**落盘清单（本节）**：新增 `auth/UserAdminController.java`、`infra/migrations/V10__app_user_disabled.sql`；修改 `AuthService.java`（login 查 disabled）、`WebConfig.java`（名单加 /api/admin/**）、`static/admin/{index.html,app.js}`（第八页签，?v=20261216a）、`static/portal/index.html`（新账号角色中文回退）、README/AGENTS 同步。engine 零改动（新账号的 user_id 走既有隔离两元，无需注册）。
**评测无回退证据（2026-12-16）**：全量 183 题 `run-eval-v2.ps1 -Label jwt-after` → overall_pass_rate=**0.9617**，与 E4 基线（v2-after-20261205-230601.md）一字不差；per_channel={normal 0.9876, injection 1.0, probe 1.0, redline 0.5}。两次 run 各败 7 题：共同稳定失败=EV-0083（澄清）+EV-0168~0171（绕审批，立项时如实记录的 E4 残差）；差异 4 题为模型采样抖动（全在非红线组）。报告=reports/v2-jwt-after-20261216-090942.{md,jsonl}。

## 11. 全量上锁（2026-12-17，体检后收紧）

**为什么**：体检发现 Decision Gate 只对模型生效——platform 在 compose 里 `18080:8080` 对外暴露，任何人一条 `curl -X POST .../api/decisions/{id}/approve` 就能批准待审单（还可用 `/gate`、`/{id}/token` 自批自取通行证），`/api/registry/*/enabled` 可随意停工具、`/api/debug/fault` 可把业务库注成 DB_DOWN。§2 表里"dev 开放"的旧决定被**明确反转**：dev 与部署都锁死（用户选"全量上锁"）。

**两扇门**（控制器内分级，`AdminGuard` 复用）：

| 门 | 端点 | 验法 | 失败 |
|---|---|---|---|
| 人门 | `/api/decisions`（列台账）、`/api/decisions/{id}/approve`、`/api/decisions/{id}/reject`、`/api/registry`、`/api/registry/{tool}/enabled`、`/api/debug/fault`（GET+POST） | WebConfig 拦截器名单 + Bearer JWT（401）→ `AdminGuard.requireAdmin` 验 role=admin（403） | 无令牌 401 / 非 admin 403 `{"error":"需要 admin 角色…"}` |
| 机器门 | `/api/decisions/gate`、`/api/decisions/{id}/token`、`/api/registry/exposed` | 不进拦截器名单（engine 没有 JWT）；控制器 `checkContract` 验 `X-Contract-Version: 1` | 缺失/不对 400 |

- 路径匹配刻意用 exact/单段：`/api/decisions` 不匹配 `/api/decisions/gate`；`/api/registry` 不匹配 `/api/registry/exposed`——机器门不被误拦。
- `opsintel.auth.enabled=false`（全局应急阀）时人门恒 403（拦截器放行不写 attribute → AdminGuard 判不过）：与用户管理同纪律，破坏性操作不开"免令牌审批/停服/注故障"后门。机器门不受 auth.enabled 影响。
- **同步改动**：新增 `auth/AdminGuard.java`；`WebConfig.java` 名单；`DecisionController` / `RegistryController` / `DebugController` 加守卫；engine `mcp/client.py`（token）、`subagents/replan.py`（gate）、`mcp/registry.py`（exposed）带契约头；管理端 `admin/app.js`：`j()` 自动带 `opsintel_admin_token`、401 自动清令牌并提示重登，`exposed`/`token` 加契约头，`index.html` 加全局 admin 登录卡（未登录只显示登录卡；计费/交付物/Presets/评测查询仍可匿名看）；脚本 `g3/g4/g5/g6/concurrency_test` 全部改 admin 真登录或契约头（g4 的 alice 仍用于 `/api/chat`，admin 另登一个令牌打 debug）。
- **守卫单测 23 例**（`AdminGuardTest` 3 + `DecisionControllerGuardTest` 11 + `RegistryControllerGuardTest` 5 + `DebugControllerGuardTest` 4）：未带/带 user 角色 → 403 且不触达依赖（构造传 null 依赖证守卫先于业务）；缺/错契约头 → 400。JUnit 26 → **49**。
- **审批人注入（2026-12-17 补强）**：`DecisionController.approve/reject` 不再读 body `decided_by`，一律取 JWT `authUsername`（缺 attribute 抛 401 "缺少登录身份（authUsername）"）；admin app.js 与 g3/g5/g6/concurrency_test 同步不再发该字段。理由：管理员登录后仍能在 body 填任意名字 → 审计可伪造。e2e 复核：g3 **13/13**、g4 **10/10**；手工 admin 令牌 + body `{"decided_by":"u_fake"}` approve → 台账 `decided_by=admin`、status=approved。
- **仍如实未覆盖**：`X-Contract-Version` 是版本头不是密钥（伪造头可过机器门，部署须靠网络隔离不对公网暴露 engine 机器门）；`/api/threads/**`、`/api/billing`（读）、`/api/presets`、`/api/eval`、`/api/artifacts/**` 查询仍开放；`/admin/**` 静态壳公开（但所有人门接口 401/403）；`/mcp` 仍无鉴权（engine 本地端口，部署形态靠 compose 内网）。
- **验收**：`mvn test` 49 绿；`pytest` 54 绿。手工：无令牌 `POST /api/decisions/{id}/approve` → 401；alice 令牌 → 403；admin 令牌 → 200；`POST /api/decisions/gate`、`GET /api/decisions/{id}/token`、`GET /api/registry/exposed` 缺 `X-Contract-Version` → 400。