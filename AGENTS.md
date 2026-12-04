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
- 运行时 Decision Gate：L0 自动 / L1 通知 / L2 人工裁决（业务写操作、交付物对外发布、replan、工具与 agent 启停）；
  无审批 token 拒执行、超时默认 reject；决策台账落 platform 库。
- 模型路由切换 = L1（风险可逆、成本经计费可见）。

## 3. 架构红线

- 方案 B：platform(Java Spring Boot 3, :8080) 主后端；engine(Python LangGraph, :2024) 内部引擎。
- 三契约：① MCP streamable HTTP（照教材仓库`app/agents/mcp/documentation.py:10-17`：
  tool_name_prefix=True、handle_tool_errors=True、gather(return_exceptions=True)）；
  ② 双向 REST 带 `X-Contract-Version`，DTO+契约测试先行；③ SSE 只经 platform 代理，engine 不对外。
- 数据归属：platform 库=用户/注册/业务/评测/计费；engine 库=checkpoint+Store；Redis 登录态限流 vs 模型重试计数。
- 容错分工：业务故障=Resilience4j(Java)；模型故障=middleware(Python)。不统一。
- engine 启动必须 `--n-jobs-per-worker 5`（默认 1 堵异步子代理）。
- 隔离三元组 user+thread+document_id 强制；MVP 不做 SaaS 多租户运营层。
- agent 切换=配置级 preset+模型+skills 三层；不收用户上传代码、不做引擎插拔层。

## 4. 本机环境约定

- JDK：机器级 `JAVA_HOME=C:\Program Files\Eclipse Adoptium\jdk-17.0.21.10002-hotspot`
  （Temurin MSI 安装时自设，agent 获授权核验修正，m00323）；**系统 PATH 不动**，系统默认 java 仍 1.8，保护其他项目；
  IDEA Project SDK 选 17；旧终端会话若 JAVA_HOME 仍是 1.8，重开终端或从机器级刷新。
- PostgreSQL 16：`F:\devtools\PostgreSQL\16\`（程序+数据，用户裁决 C 盘空间紧张）；
  psql=`F:\devtools\PostgreSQL\16\bin\psql.exe`；:5432；超管 postgres/opsintel（仅本地）。
- Redis：本机服务 :6379。无 Docker；docker-compose.yml 仅部署参考。
- uv 缓存：用户级 `UV_CACHE_DIR=F:\devtools\uv-cache`；Maven 仓库 `F:\devtools\maven-repo`（~/.m2/settings.xml）。
- 模型：默认阿里云百炼 DashScope compatible-mode（base_url=https://dashscope.aliyuncs.com/compatible-mode/v1，
  MODEL_NAME=qwen-plus；一把 key 调 100+ 模型，用户裁决 m00362）；备选 DeepSeek（.env 内有注释切换法）；
  agent 主模型必须支持 function calling；跨模型 fallback 优先同平台内换模型。
- 密钥：只填 `engine/.env`（已 gitignore），不进聊天、不进 commit。
- 终端实为 **Windows PowerShell 5.1**（非 pwsh7）：.ps1 必须 UTF-8 带 BOM；Invoke-WebRequest 加
  `-UseBasicParsing`；中文 body 显式 UTF8 字节；`-Dkey=value` 加引号。详见 docs/wiki/01-windows-env-pitfalls.md。
- 启动一律走脚本（绕中文路径/GBK/非管理员坑，wiki/01），且都以**常驻后台 job** 跑（job 结束会整树回收子进程）：
  `scripts/run-postgres.ps1`（:5432 非服务）、`scripts/run-engine.ps1`（:2024）、`scripts/run-platform.ps1`（:8080）。
- checkpoint 形态（用户裁决 m00876）：公开 dev 服务器只落 `engine/.langgraph_api/*.pckl`（重启可恢复）；
  PG 落库属部署形态（阶段 7 装 Docker 再验）。G1 断言 3 = 重启恢复：
  `scripts/g1-check.ps1` → 重启 engine → `scripts/g1-recovery.ps1`。graph 禁自绑 checkpointer（langgraph-api 拒绝）。
- GitHub：gh CLI 已装；每更新 commit+push；仓库先私有、阶段 7 包装后转公开（用户裁决 m00445）。

## 5. 推进与沉淀

- 门禁制 G0–G7，不赶日期；顺序约束：评测集早建(2)、Java 优势区(3/4)先于新学习区(5)、包装(7)最后。
- 每阶段末：一段 wiki（docs/wiki/）+ 一次 commit（git add -A 全量）；中断靠 wiki 恢复。
- 卡住超半天：Python 回教材仓库wiki+源码；Java 回官方文档+最小复现；仍卡缩范围保门禁。
- 评测 ground truth 由 mock 业务库 SQL 自动算；评测必含越权与绕审批用例。
- 面试资产随做随攒：tradeoff+数字（hit@k/faithfulness/成功率/P95/单任务成本）；AI 单测人工审查记录进 repo。

## 6. 讲解风格（用户偏好，m02619）

- 讲代码用 **ASCII 框图 + 箭头链**（一环套一环），用户靠这种图理解项目；以后讲解默认画这种图。
- Java 侧按 **Controller → Service → Mapper/DAO** 分层讲；本项目无独立 Mapper，Service 内嵌 JdbcTemplate（兼 DAO），要讲清这点。
- Python 侧也按"入口 → 工具 → 客户端/能力 → 存储"分层讲，并给出**从哪个文件看起的阅读顺序**。
- 抽象定义讲不通时换"比喻 + 本项目真数据代入"；每站贴承重代码行 + 行号 + 为什么。
- 用户自己写的理解/图要校验：对的肯定，错的指出并给真代码佐证（如 MCP 路径不走 X-Contract-Version、评测不用 ragas/不调 engine chat）。
