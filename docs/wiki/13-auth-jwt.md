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
| 无令牌直接打 `/api/chat`、`/api/docs/**`（401） | 管理端 `/admin/**` 与 `/api/decisions|registry|billing|presets|artifacts` 仍 dev 开放 |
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
| admin | u_admin | admin123 | admin（本期管理端仍开放，账号留位） |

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
| `scripts/g3_flow.py` | 只打 `/api/decisions/**`（不在名单）无需改 |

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

单测：`cd platform; mvn -q test` → JwtServiceTest 7 + PasswordUtilTest 7 + ApprovalServiceDigestTest 4 = 18 绿。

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
