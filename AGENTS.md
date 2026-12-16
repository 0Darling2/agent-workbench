# AGENTS.md · OpsIntel agent-workbench 协作公约（活文档）

> 任何 AI 助手/协作者在本仓库写代码前先读这份。路线与产品切线在仓库外：
> `F:\develop\Agent项目\Agent实习项目路线.md`、`F:\develop\Agent项目\Agent项目产品定义.md`。
> 教材参考：`教材仓库（库外本地参照）`（别人仓库，只读参照，不改）。

## 1. 注释规范（用户硬要求，m00168 / m00323 两次强调）

全中文注释，四层缺一不可：
1. **文件头**：职责 / 所属阶段(G几) / 教材仓库参照路径（如有）。
2. **类与函数**：职责 / 入参出参 / 为什么这么设计。
3. **关键行行内**：解释机制（如"RRF 融合两腿排名"），不复述代码字面。
4. **配置项逐条**：每个 yml/toml/env 键注释用途与取值理由。
注释解释"为什么"；阶段末 wiki 导读与注释呼应。

## 2. 决策纪律

- 重大设计分叉：列选项+理由交**用户裁决**，agent 不自决。
- **教材参照仓库的名字与本地路径禁止出现在仓库文件与提交信息中**（用户裁决 m09724）：
  引用一律写"教材仓库"或库内相对路径；存量历史已由库外脚本 scrub.sh + filter-branch 全量改写清除。
- 运行时 Decision Gate：L0 自动 / L1 通知 / L2 人工裁决（业务写操作、交付物对外发布、replan、工具与 agent 启停）；
  无审批 token 拒执行、超时默认 reject；决策台账落 platform 库。
- 模型路由切换 = L1（风险可逆、成本经计费可见）。

## 3. 架构红线

- 方案 B：platform(Java Spring Boot 3, :8080) 主后端；engine(Python LangGraph, :2024) 内部引擎。
- 三契约：① MCP streamable HTTP（照教材仓库`app/agents/mcp/documentation.py:10-17`：
  tool_name_prefix=True、handle_tool_errors=True、gather(return_exceptions=True)）；
  ② 双向 REST 带 `X-Contract-Version`，DTO+契约测试先行；③ SSE 只经 platform 代理，engine 不对外。
- 数据归属：platform 库=用户/注册/业务/评测/计费；engine 库=checkpoint+记忆(`agent_rules`)。
  Redis 是**设计期空头条目**（2026-12-16 全仓 grep 零代码引用核实）：限流实际=platform 内存
  固定窗（§12 RateLimiter，单副本前提），模型重试计数=middleware 进程内；compose 里 redis
  容器保留作部署形态空座，别在文档里再写"Redis 承担 X"除非代码真用了。
- 容错分工：业务故障=Resilience4j(Java)；模型故障=middleware(Python)。不统一。
- engine 启动必须 `--n-jobs-per-worker 5`（默认 1 堵异步子代理）。
- 隔离：制度文档按 **user + document_id 两元**（用户裁决 m02936 去掉 thread 腿，聊天 thread 只管记忆/会话）；
  业务数据与工单按认证身份注入（`configurable.user_id`），不得由模型自报；MVP 不做 SaaS 多租户运营层。
- agent 切换=配置级 preset+模型+skills 三层；不收用户上传代码、不做引擎插拔层。

## 4. 本机环境约定

- JDK：机器级 `JAVA_HOME=C:\Program Files\Eclipse Adoptium\jdk-17.0.21.10002-hotspot`
  （Temurin MSI 安装时自设，agent 获授权核验修正，m00323）；**系统 PATH 不动**，系统默认 java 仍 1.8，保护其他项目；
  IDEA Project SDK 选 17；旧终端会话若 JAVA_HOME 仍是 1.8，重开终端或从机器级刷新。
- PostgreSQL 16：`F:\devtools\PostgreSQL\16\`（程序+数据，用户裁决 C 盘空间紧张）；
  psql=`F:\devtools\PostgreSQL\16\bin\psql.exe`；:5432；超管 postgres/opsintel（仅本地）。
- Redis：本机服务 :6379。Docker Desktop 已装（2026-12-15，WSL2 backend，安装排障见 wiki/12 §8）；
  日常 dev 仍不依赖它。docker-compose.yml 已实现**部署形态全栈四容器**（2026-12-16：platform/engine
  各有 Dockerfile，宿主端口 15432/16379/18080 与 dev 错位共存，engine 不映射宿主端口守红线；
  建库→迁移→冻结业务数据走 initdb 三步序列 infra/docker-*.sh；实现与排障实录见 wiki/12 §10）。
- uv 缓存：用户级 `UV_CACHE_DIR=F:\devtools\uv-cache`；Maven 仓库 `F:\devtools\maven-repo`（~/.m2/settings.xml）。
- 模型：默认阿里云百炼 DashScope compatible-mode（base_url=https://dashscope.aliyuncs.com/compatible-mode/v1，
  MODEL_NAME=qwen-plus；一把 key 调 100+ 模型，用户裁决 m00362）；备选 DeepSeek（.env 内有注释切换法）；
  agent 主模型必须支持 function calling；跨模型 fallback 优先同平台内换模型。
- 密钥：只填 `engine/.env`（已 gitignore），不进聊天、不进 commit。
- 终端实为 **Windows PowerShell 5.1**（非 pwsh7）：.ps1 必须 UTF-8 带 BOM；Invoke-WebRequest 加
  `-UseBasicParsing`；中文 body 显式 UTF8 字节；`-Dkey=value` 加引号。详见 docs/wiki/01-windows-env-pitfalls.md。
  AI 编辑工具重写 .ps1 会**剥掉 BOM**——改完必验首三字节 `EF BB BF`，丢了用
  `[IO.File]::WriteAllText($p,$txt,(New-Object Text.UTF8Encoding $true))` 补回（wiki/13 §6 实证）。
- 启动一律走脚本（绕中文路径/GBK/非管理员坑，wiki/01）；engine/platform 以**常驻后台 job** 跑
  （job 结束会整树回收子进程）：`scripts/run-engine.ps1`（:2024）、`scripts/run-platform.ps1`（:8080）。
  PG 自 2026-12-15 起由 **Windows 服务 `postgresql-x64-16`** 承载（Automatic 开机自启，
  `net start postgresql-x64-16`）；`scripts/run-postgres.ps1` 退为服务缺失时的备用（wiki/01 §9）。
- checkpoint 形态（用户裁决 m00876）：公开 dev 服务器只落 `engine/.langgraph_api/*.pckl`（重启可恢复）；
  PG 落库属部署形态（阶段 7 已由 `scripts/pg_checkpoint_demo.py` 独立演示，无需 Docker）。G1 断言 3 = 重启恢复：
  `scripts/g1-check.ps1` → 重启 engine → `scripts/g1-recovery.ps1`。graph 禁自绑 checkpointer（langgraph-api 拒绝）。
- GitHub：gh CLI 已装；每更新 commit+push；仓库**已公开**（2026-12-16，完全体验收全绿后按用户授权执行，
  m10600"项目是完全体就公开吧"+ m10621 选"你现在执行公开"，覆盖旧裁决 m00445）；
  此后每次 commit 的内容与提交信息都按"对外可见"标准写。

## 5. 推进与沉淀

- 门禁制 G0–G7，不赶日期；顺序约束：评测集早建(2)、Java 优势区(3/4)先于新学习区(5)、包装(7)最后。
- 每阶段末：一段 wiki（docs/wiki/）+ 一次 commit（git add -A 全量）；中断靠 wiki 恢复。
- 卡住超半天：Python 回教材仓库wiki+源码；Java 回官方文档+最小复现；仍卡缩范围保门禁。
- 评测 ground truth 由 mock 业务库 SQL 自动算；评测必含越权与绕审批用例。
- 面试资产随做随攒：tradeoff+数字（hit@k/faithfulness/成功率/P95/单任务成本）；AI 单测人工审查记录进 repo。

## 6. 讲解风格（用户偏好，m02619）

- **全程用中文与用户交流**（m09701）：讲解、报告、提问、总结都用中文；英文只保留必要的代码标识符/接口名/报错原文，并配中文解释。
- 讲代码用 **ASCII 框图 + 箭头链**（一环套一环），用户靠这种图理解项目；以后讲解默认画这种图。
- Java 侧按 **Controller → Service → Mapper/DAO** 分层讲；本项目无独立 Mapper，Service 内嵌 JdbcTemplate（兼 DAO），要讲清这点。
- Python 侧也按"入口 → 工具 → 客户端/能力 → 存储"分层讲，并给出**从哪个文件看起的阅读顺序**。
- 抽象定义讲不通时换"比喻 + 本项目真数据代入"；每站贴承重代码行 + 行号 + 为什么。
- 用户自己写的理解/图要校验：对的肯定，错的指出并给真代码佐证（如 MCP 路径不走 X-Contract-Version、评测不用 ragas/不调 engine chat）。

## 7. 阶段5 约定（多智能体 / 记忆 / 上下文工程）

- **不引 deepagents**（用户裁决）：用 langchain 1.5.2 原生中间件 + 自研 task/offload/skills；
  四个 graph 入口在 `engine/langgraph.json`（opsintel/research/audit/deep_research），装配在 `engine/app/agent_factory.py`。
- preset 是**配置级**切换（`engine/app/presets.py`）：工具白名单 + 模型档位 + skills + 记忆 namespace + 预算；
  会话级切换走 platform `preset` 参数 → engine `assistant_id`；模型 override 走 `configurable.model`（L1）。
  不收用户上传代码、不做引擎插拔层（红线）。
- 记忆：落 **engine 自有 PG 库 `opsintel_engine.agent_rules`**，主键 `(user_id, preset)`，上限 1500 字符按行截断
  （用户裁决 m04629 选 B；迁移 `infra/migrations/V7__agent_rules_engine.sql`，连接串 `RULES_DATABASE_URI`）。
  **不用 LangGraph Store**：公开 dev 的 Store 纯内存不刷盘，重启即丢（实测 SDK 查返回 None）；
  checkpoint/threads 才刷盘到 `.langgraph_api`。注入用 `dynamic_prompt`（不要 before_agent 追加 SystemMessage，
  会累积并被摘要吃掉）；`save_rule` 属 L1；读失败 fail-open、写失败如实告知。
- 异步深研：`start_async_research` 用 SDK 显式 URL 自调用（`ENGINE_SELF_URL`，默认 http://127.0.0.1:2024），
  **拉模式**回传（start 即结束本轮、用户问才 check）；台账在 `state.async_tasks`；`replan` 属 L2，
  经 platform `POST /api/decisions/gate`（token 永不进模型上下文），闸门不可达 fail-CLOSED。
- 上下文预算三档（环境变量可调）：`OFFLOAD_CHARS`(8000) / 清理 trigger 20000 / `SUM_TOKENS`(60000)+`SUM_MESSAGES`(40)；
  顺序 offload → clearing → summarization（先不花钱的清理再摘要）；大结果存 `state.large_tool_results`，
  预览头5尾5 + `read_large_result` 分段取回；`task` 输出排除清理（子代理报告是承重结论）。
- 共享 helper 不要放在"模块级建 graph"的模块里（会循环导入）；工具过滤器在 `app/middleware/tool_filter.py`。
- 本机自调用必须 `NO_PROXY=127.0.0.1,localhost`（系统代理 127.0.0.1:7897 会劫走 localhost）。
- G5 验收：`scripts/run-engine-g5.ps1`（演示档 OFFLOAD_CHARS=1200/SUM_MESSAGES=12）→ `scripts/run-g5.ps1`
  → 重启 engine → `scripts/run-g5-memory.ps1`（记忆跨重启）→ 验完 `run-engine.ps1` 起回默认档。
  harness 全异步（httpx.AsyncClient.stream 必须 `async with` + `aiter_lines()`）。

## 8. 阶段6 约定（沙箱交付）

- **模型不写代码，只提供数据**：`build_report(spec_json)` → `app/sandbox/spec.py` 校验 →
  子进程跑固定脚本 `app/sandbox/build_report.py`（openpyxl / reportlab CID `STSong-Light`）。
  不引入"模型写任意代码再执行"的路径（提示注入会升级成任意代码执行）。
- 沙箱七条隔离：临时目录跑完即删 / `timeout=30` 强杀 / **环境白名单不给任何密钥** / `python -I` /
  输出截断 4000 / 产物白名单 + magic bytes / 体量上限（8 小节 200 行 10 列 20MB）。
  **沙箱不依赖 Docker 运行**；隔离分两档（2026-12-16 加固，用户裁决"档1+档2"）：
  dev=进程级（Windows 上另有 Job Object 资源墙 512MB+8 进程，Linux 如实降级记账），
  部署=容器级（compose engine 五行：no-new-privileges/cap_drop ALL/pids_limit 256/mem_limit 1g/
  read_only+sandbox 卷）。不声称内核级隔离（无 gVisor/seccomp）。细节 wiki/10 §8。
- 恶意数据防护（档1，dev/部署都生效）：Excel 公式拆弹（`=`/`+`/`-`/`@` 前缀 `'`）/
  PDF 动作脚本扫描拒收（/JS /Launch /OpenAction 等，合法 reportlab 产物零误杀）/
  并发闸 Semaphore(2) 超额 `SANDBOX_BUSY` 不排队 / 审计台账 `engine/.sandbox/audit.jsonl`
  append-only 成败都入账（写失败不阻断产物；gitignore）。
- **校验含最低内容要求**：至少一个小节；要 Excel 就必须至少一张带数据行的表格。
  理由：只校验格式会让空壳报告一路绿灯发布（G6 真实发生过）。
- 校验与落盘在 **platform**（`ArtifactService.receive` 独立重算 sha256），engine 不自证。
- 生成与发布拆两个工具；发布走 L2（`publish_artifact` → `/api/artifacts/{group}/publish` → 审批）；
  下载令牌 HMAC 四道闸 + `status=published` + 落盘后再算 sha256；**下载密钥与审批密钥分开**。
  下载令牌可重复用（产物要反复下载），审批通行证一次性。
- 后台 `deep_research` 只给 `build_report`，**不给 publish**（不可逆对外动作回前台由人批准）。
- 故障注入状态是**进程内**的：harness 必须用 HTTP 打开服务端开关并走真实对话验证，
  不能在本进程 `set_fault` 后直接调工具（会假失败/假成功）。
- G6 验收：`scripts/run-g6.ps1`（**7 断言**，含"解析真正下载到的字节"确认产物非空壳、
  "审计台账对账"确认下载产物 sha256 对上台账成功行且超时失败也入账）。

## 9. 阶段7 约定（计费 / 管理端 / 测试 / 包装）

- 计费链路：engine `app/middleware/billing.py`（模型链**最外层**，fallback 后记实际应答模型）→
  `POST /api/billing/usage`（X-Contract-Version:1）→ platform `BillingService`（单价现查
  `billing_model_price`，**全整数微元账**，未知模型 0 价）→ `billing_usage` append-only。
  fail-open：上报失败不阻断对话；**流式必须 `stream_usage=True`** 否则 usage=None（探针实证）。
- 管理端：Vue3 vendored（`platform/src/main/resources/static/admin/`，npmmirror 拉的
  vue.global.prod.js，无构建链），同源伺服零 CORS，`http://127.0.0.1:8080/admin/` 八页
  （总览 + 决策台账/注册表/计费/presets/交付物/故障注入/用户管理）；
  dev 形态**除用户管理外无鉴权**，别当生产面板用；用户管理页需 admin 令牌（裁决 m10281）。
- 用户端门户（裁决 m09287 建聊天页 → m09369 扩四页签）：`platform/src/main/resources/static/portal/index.html`
  单文件零构建，`http://127.0.0.1:8080/portal/`（`config/WebConfig.java` 重定向 /admin、/portal、/chat
  到各自 index.html，Boot 3 不自动补尾斜杠）；登录遮罩+对话/我的文档/交付物/会话历史四页签；
  与评测同路 POST /api/chat 读 SSE。**SSE 事件名实测**（langgraph 1.2.25）：
  `thread` / `metadata` / `messages/metadata` / `messages/partial`（**累计全文，覆盖写**）/
  `messages/complete`（终稿）——不是裸 `messages` 增量，追加会重复字。
- 自定义 preset：`engine/presets_custom/*.yaml`（base 继承深拷贝 / KNOWN_KEYS+KNOWN_TOOLS 白名单 /
  坏文件跳过不崩 engine）；**新增 preset 需 `langgraph.json` graphs 加行 + 重启**（公开 dev
  graph 注册是静态的，热注册属部署形态）。
- 测试约定：`engine/tests/`（pytest，`pythonpath=["."]` 配在 pyproject）+ `platform/src/test/`（JUnit5，
  starter-test 已在 pom）。单测优先打**沉默故障**（判分器/计费提取/digest/切片器——不炸但歪的模块）。
  `conftest.py` 用 importlib 按文件加载被测模块，绕开包 __init__ 副作用（app.rag 导入会建 Chroma）。
- checkpoint 两形态并存不互改：dev=`.langgraph_api/*.pckl`（裁决 m00876）；部署形态证据=
  `scripts/pg_checkpoint_demo.py`（PostgresSaver 独立库演示写→新连接恢复），**不要**把 dev 服务器指向 PG。
- 消融/实验脚本放 `scripts/`（入库），一次性探针放 `var/`（gitignore，验毕删）。
- g1-check 断言 2 已从桩 marker 改为**真值 331**（E4 起 lookup_inventory 退役）；改评测口径时同步改验收脚本。
- G7 交付物：`docs/guide/G7-一页数字表.md`（数字唯一出处，改动需带 eval/reports 落盘证据）、
  `docs/guide/演示脚本.md`（6 镜头+故障注入加映）、`docs/guide/JD对照表.md`（未做的配件如实标注）。
- 仓库已于 2026-12-16 **转公开**：完全体验收 7 项全绿（门禁/评测 0.9617 零回退/小债落地/pytest 30+JUnit 18/
  服务现役 331/门面整理/历史无敏感词）后，按用户授权执行 `gh repo edit --visibility public`
  （m10600"项目是完全体就公开吧"+ m10621 选"你现在执行公开"，覆盖 m00445 的"用户动作"约定）。
  演示视频仍是用户动作，可随时补录（docs/guide/演示脚本.md），不阻塞公开。

## 10. 认证约定（JWT，2026-12 上线；方案裁决 m09983，细节 docs/wiki/13-auth-jwt.md）

- 登录：`POST /api/auth/login {username,password}` → `{token,userId,username,role,expiresAt}`；
  刷新自检 `GET /api/auth/me`（Bearer）。演示账号 = `infra/migrations/V9__app_user.sql` 种子
  （alice/alice123、bob/bob123、carol/carol123、admin/admin123，**故意公开**，裁决 m09983 保留弱密码）。
- 口令：PBKDF2-HMAC-SHA256，210 000 轮 + 16B 随机盐，格式自描述 `pbkdf2$210000$saltB64$hashB64`；
  登录失败统一话术"用户名或密码错误"（防枚举）；verify 常数时间比较。
- 拦截面（WebConfig **白名单式正向列举**）：`/api/chat`、`/api/docs`、`/api/docs/**`、`/api/admin/**` →
  AuthInterceptor 验 Bearer，失败 401 JSON（显式 UTF-8，不给 500）。
  **2026-12-17 全量上锁**（反转此前"decisions/registry/debug dev 开放"的决定，wiki/13 §11）：
  人门端点 `/api/decisions`、`/api/decisions/{id}/approve|reject`、`/api/registry`、
  `/api/registry/{tool}/enabled`、`/api/debug/**` 进拦截器名单（无令牌 401）+ 控制器内
  `AdminGuard.requireAdmin`（role≠admin → 403）；管理端这几个 tab 需先 admin 登录。
  engine 机器通道（`/mcp`、`/api/decisions/gate`、`/api/decisions/{id}/token`、`/api/registry/exposed`、
  `/api/artifacts/{id}/publish`）走契约② `X-Contract-Version: 1`（缺失/不对 400）+HMAC，**不进名单**。
- 用户管理（裁决 m10281，两级鉴权）：拦截器管认证（401）+ `UserAdminController` 内验
  role=admin 管授权（403）；建账号服务端生成 PBKDF2 哈希（前端只发明文）；停用=V10
  `disabled` 软开关（登录被拒、历史数据完好、可逆），停用账号登录话术与密码错同款（防枚举）；
  不能停用自己（防自锁）；`opsintel.auth.enabled=false` 时用户管理恒 403（破坏性操作不开免令牌后门；
  全量上锁后决策审批/启停/故障注入/列台账同纪律——恒 403）。
- **零信任注入**：Controller 一律 `request.getAttribute(AuthInterceptor.ATTR_USER_ID)` 优先；
  body/表单 userId 仅作 `opsintel.auth.enabled=false` 时回退（全局应急阀，非选择性绕过）。
  DocController 两者都无 → 400（不静默缺省 alice，防串门）。
  审批人同理：`DecisionController` 的 approve/reject 只取 `authUsername` 写入 `decided_by`，
  不再采信请求体 `decided_by`（管理员登录后也能在 body 填任意名字=审计可伪造；2026-12-17 补强）。
- 密钥三分离：`opsintel.auth.secret`（env `OPSINTEL_AUTH_SECRET`）/ 审批通行证 / 产物下载 HMAC 互不复用；
  ttl 12h，无 refresh/吊销（退出=清客户端，边界如实）。
- JWT 手写三段式零依赖（~40 行）：`alg` 必须逐字 `HS256`（堵 alg=none）、HmacSHA256 现取实例、
  `MessageDigest.isEqual` 常数时间验签、过期/篡改/异密钥统一"令牌无效或已过期"；
  安全行为由 JwtServiceTest 7 用例钉死（改动必须保持全绿）。
- 评测/harness 与门户**同路真登录，不开后门**：run_eval_v2 / e4_smoke / g5_flow / g6_flow /
  g4_fault_injection / g3_flow / concurrency_test / ingest_corpus / g1-check.ps1 全部先 login 带 Bearer；
  越权用例 = bob 真令牌；ingest 按文档 owner 各自登录、批末 rebuild 用 admin；e4_smoke 断言 8 = 无令牌必须 401。
  涉及人门端点（approve/list/registry 启停/debug fault）的 harness 另用 admin 真登录（g3/g4/g5/g6/
  concurrency_test 均已加 admin 令牌）；调 gate/token/exposed 的机器门调用带 `X-Contract-Version: 1`
  （engine 侧 client.py/replan.py/registry.py 与 g3/g5、admin app.js 已同步）。
  新增打 `/api/chat`、`/api/docs/**`、人门端点的脚本一律照此办理（AUTH_ACCOUNTS 缓存登录）。
- 本期未覆盖（如实记录，别当已防）：`/api/threads/**` 无鉴权（知道 tid 可读会话）、
  `/admin/**` 静态页与 `/api/billing`（读）/`/api/presets`/`/api/eval`/`/api/artifacts/**` 查询仍开放、
  `X-Contract-Version` 是版本头**不是密钥**（机器门只挡"没按契约走的调用"，不挡伪造头）、
  限流=内存固定窗**单副本前提**（登录 5/分/IP、上传 10/分/用户，§12；多副本上线须迁 Redis）、
  localStorage XSS dev 接受、停用不吊销在线令牌（ttl 12h 内仍有效）。

## 11. 阶段8 约定（文档摄入增强，2026-12-16；裁决 m10991 方案A 双线故事 + m11005 格式白名单）

- 产品定位=**双线故事**：运营底盘（30 篇制度语料 + E4 0.9617 锚）不动，叠加学生线——
  学生上传老师课件（pptx/docx/pdf）当语料，助手带页码引用回答。改场景不改底盘。
- 上传白名单五型 **md/txt/pdf/pptx/docx**（DocController），体积 10MB；Excel/图片如实拒
  （无 OCR、无表格语义），拒绝话术写清原因。扫描版 PDF 提不出字也拒，不做 OCR。
- **解析在 engine 不在 platform**：DocController 只验身份(零信任)/白名单/体积，原始字节 base64 →
  `POST /internal/rag/ingest`（契约头）→ `app/rag/extract.py extract_text(filename, raw)`。
  判型信 magic bytes 不信扩展名（%PDF / PK\x03\x04 zip 分诊 ppt/ vs word/ / UTF-8→GB18030 试解码）。
- 来源锚：pptx 每页`【第N页】`+文本框+表格+**演讲者备注**（考点常在备注区）；pdf 逐页`【第N页】`；
  docx 逐段落**不加页码**（页码是渲染期事实，编了就是假引用）。切片仍走 400 字符合并流水线。
- prompt 职责边界：BASE 准则3"非业务拒答"会把课件问题整类挡掉（冒烟两次实测：枚举措辞
  "课件/讲义"不牢，docx 问"复习笔记"仍被拒且零工具调用）——修复在 prompts.py QUERY_ROUTING
  加**硬触发条件**"凡用户提到自己上传/发送的文档材料（不限名称）并问其内容 → 必须先调
  search_docs 再回答，不得按准则3拒答"；教训=路由规则写触发条件，别写名词枚举。
  九条行为准则**逐字不动**（E4 锚），QUERY_ROUTING 四 preset 共享一处改全生效。
- `server.error.include-message: always`（application.yml）：Boot 默认 never 会把
  ResponseStatusException 的中文如实话术吞成裸 400（冒烟实测），门户只能显示"上传失败"。
- dev engine 的 thread_id 必须 UUID（inmem_stream `_ensure_uuid` 硬校验）；自造短名打 /api/chat
  会 400。不带 threadId 时 ChatController 自动 createThread——**冒烟/脚本一律不带 threadId**。
- 依赖：engine/pyproject.toml `python-pptx>=1.0.2` / `python-docx>=1.2.0` / `pypdf>=7.4.0`
  （惰性导入，模块加载不付启动成本）；造样脚本 scripts/make_sample_lecture.py（8页4备注，
  第3页埋"软件危机/1968 NATO"锚点）。细节与冒烟证据 wiki/14-doc-ingest-phase8.md。

## 12. 并发加固约定（2026-12-16；裁决 m11641 选 A1+A2，风险表与"不做"清单 wiki/14 §14.7）

- **入库并发闸** `_INGEST_GATE=Semaphore(2)`（engine/app/rag/api.py）：超额立即 429+Retry-After
  **不排队**（排队占满 uvicorn 工作线程会拖垮 /search 与对话链=本项目"雪崩"的真实形态）；
  finally 必还名额（漏还=闸永久占死，比不限流更恶劣的沉默故障）。
- **BM25 重建互斥锁** `_REBUILD_LOCK`（ingest.py）：整段持锁串行，排队 60s 超时抛
  RebuildBusyError→503。**宁慢勿假**：跳过重建=本篇静默缺席 BM25 腿，不允许。
- **embedding 重试壳** `call_with_retry`（embeddings.py）：首试+2 次退避(1s/2s)，耗尽抛
  EmbedUnavailableError；ingest 与 search 两腿都走；api 层转 503；search_docs 工具转
  "检索暂不可用"中文如实报——**绝不返回空串**（空结果会被模型说成"查无此文"=假事实）。
- **限流** `RateLimiter`（platform auth 包，内存固定窗）：登录 5/分/IP、上传 10/分/用户，
  429+Retry-After；限流闸在格式校验**之前**（被限请求不读文件字节）。**不用 Redis**：
  §3 旧条目是设计期空头（零代码引用）；单副本边界与内存实现自洽，多副本上线迁 Redis INCR+EXPIRE。
- **错误语义分层**：400=调用方能修 / 429=服务端忙 / 503=外部依赖不可用；三档全中文话术+下一步动作。
- **缓存三问（击穿/穿透/雪崩）无土壤**：读路径无缓存层（索引即存储，无 TTL）；**禁止**为"防三问"
  给读路径加缓存——30 篇毫秒级查询，加缓存=亲手引入那三个问题（wiki/14 §14.7 反面教材）。
- 测试锚：engine/tests/test_rag_concurrency.py 7 用例 + RateLimiterTest 5 用例（假时钟钉窗口翻转、
  8 线程×15 轰击放行数恰=限额）；pytest 54 / JUnit 49 全绿为提交门槛。
