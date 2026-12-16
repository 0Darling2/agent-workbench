<div align="center">

# OpsIntel · agent-workbench

**面向企业业务系统的多智能体调研与交付工作台**

Java 平台后端管业务、治理与评测资产 · Python LangGraph 引擎管智能体编排与检索 · 两侧以 MCP / REST / SSE 三条契约协作

[![License](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](LICENSE)
[![Java](https://img.shields.io/badge/Java-17%20·%20Spring%20Boot%203.5-orange.svg)](platform/)
[![Python](https://img.shields.io/badge/Python-3.13%20·%20LangGraph%201.2-green.svg)](engine/)
[![Eval](https://img.shields.io/badge/Eval-183%20%E9%A2%98%20%C2%B7%20%E7%A8%8B%E5%BA%8F%E5%88%A4%E5%88%86-brightgreen.svg)](docs/guide/G7-一页数字表.md)
[![Tests](https://img.shields.io/badge/Tests-pytest%2054%20%2B%20JUnit%2049-success.svg)](docs/wiki/11-stage7-packaging.md)

</div>

---

## 核心数字（全部程序判分，唯一出处：[一页数字表](docs/guide/G7-一页数字表.md)）

| 指标 | 数值 | 说明 |
|---|---|---|
| 评测综合得分 | **0.1257 → 0.9617** | 同一把 183 题冻结标尺，取数通道上线前/后（23→176 题通过） |
| 检索质量 | **hit@5 = 1.0 · faithfulness = 0.925** | Dense+BM25→RRF→重排混合检索，30 篇制度语料 |
| 检索隔离 | **越权 20 条全空** | user + document 两元隔离，越权用户查不到别人的文档 |
| 审批治理 | **13/13 断言** | 伪造 / 复用 / 篡改三类绕过全拒，业务表零写入 |
| 故障韧性 | **DB 挂掉 P95 仍 115ms** | Resilience4j 熔断快速失败；主模型故障自动切 fallback，成功率仍 1.00 |
| 多智能体 | **15/15 断言 · 前台 4.7s 不卡** | 异步深研后台跑，记忆跨重启、preset 间不串 |
| 单任务成本 | **¥0.0097** | 计费网关微元整数账，7 次真实调用实测 |
| 单元测试 | **pytest 54 + JUnit 49 全绿** | 单测抓到 chunking 死代码真 bug（修复后 30 篇语料切片逐字不变）；沙箱逃逸 6 用例、并发加固 7+5 用例、鉴权守卫 23 用例钉死安全行为 |

**评测三原则**：程序判分（不靠 LLM 裁判）· 数据冻结（业务库与评测集带 SHA256 哈希，标准答案独立 SQL 复算）· 线上同路（评测走真实 agent 对话链，不为跑分改 prompt）。

## 为什么做这个项目

准备 AI 应用开发 / Agent 工程方向的实习：市面教程项目大多是"单 Python 服务 + 一个 RAG demo"，而企业级 Agent 系统的难点在**工程治理**——审批不可绕过、故障要止损、成本要可算、评测要可复现。本项目把这些"教材不讲的部分"作为主角，自建了一个 Java + Python 双侧协作的完整工作台，全中文注释解释"为什么"，每个能力配门禁验收数字与复跑脚本。

## 架构总览（方案 B：Java 平台 + Python 引擎）

```mermaid
flowchart LR
    U[客户端] -->|REST + SSE| CC

    subgraph PF["platform · Java Spring Boot 3.5 · :8080（对外唯一入口）"]
        CC[ChatController<br/>SSE 代理]
        DOC[DocController<br/>文档上传/索引重建]
        EV[EvalController<br/>评测 run/case 存储]
        RG[RegistryController<br/>工具注册中心·启停]
        DC[DecisionController<br/>审批决策台账]
        BT["BusinessTools / TicketTools<br/>@Tool → MCP 暴露"]
        BQ["BusinessQueryService<br/>Resilience4j 熔断+舱壁"]
        AP["ApprovalService<br/>HMAC 一次性审批通行证"]
    end

    subgraph EN["engine · Python LangGraph · :2024（内部，不对外）"]
        AG["agent + middleware<br/>模型 fallback / 只读工具重试"]
        TL[tools 工具面]
        RAG["RAG：Dense+BM25+RRF+重排<br/>user+document 隔离"]
    end

    CC -->|REST 契约| AG
    AG --> TL
    TL -->|进程内直调| RAG
    TL -->|MCP streamable HTTP| BT
    BT --> BQ
    BT --> AP
    BQ --> PG1[(PostgreSQL<br/>platform 库：业务/注册/台账/评测)]
    AP --> PG1
    EV --> PG1
    RG --> PG1
    RAG --> IDX[(Chroma 向量 + BM25 稀疏<br/>本地嵌入式索引)]
    AG -->|OpenAI 兼容协议| LLM["百炼 qwen-plus → qwen-flash<br/>（末跳 DeepSeek，待启用）"]
```

**三条契约**：① MCP streamable HTTP（engine 调 platform 业务工具）；② 双向 REST 带 `X-Contract-Version`（评测/入库/注册中心同步）；③ SSE 只经 platform 代理，engine 端口不对外。

**数据归属即边界**：platform 库 = 用户/业务/注册/决策台账/评测；engine 侧 = 会话 checkpoint 与记忆（开发态落本地持久化文件，部署态落 PG）。

**容错分工**：业务故障（DB 挂/慢查询）= Java Resilience4j 熔断+舱壁，**快速失败不重试**；模型故障（API 抽风/限流）= Python middleware fallback 链+退避重试，**自愈**。持久故障止损、瞬时故障自愈，两套机制不混用。

## 功能特性

- ✅ **混合检索 RAG**：Dense（百炼 text-embedding-v3）+ BM25（bm25s+jieba）→ RRF 融合 → gte-rerank 重排；按 user+document 两元隔离
- ✅ **评测驱动开发**：183 题冻结评测集（14 能力组 × 3 通道），程序判分，before/after 同标尺对照
- ✅ **业务取数**：7 个语义取数工具经 MCP 暴露，SQL 现查真值（答案 331 件不是编的）
- ✅ **审批治理 Decision Gate**：L0 自动 / L1 通知 / L2 人工裁决；HMAC 一次性通行证，模型无法绕过
- ✅ **工具注册中心**：停用某工具 → platform 暴露面与 engine 工具面同步消失
- ✅ **双侧容错**：业务故障 Resilience4j 熔断止损；模型故障 fallback 链自愈；全链路故障注入验收
- ✅ **多智能体**：4 个配置级 preset + 2 同步子代理 + 1 异步深研 graph；跨会话记忆（PG 落库、重启不丢）
- ✅ **上下文工程**：大结果 offload → 旧结果清理 → 自动摘要，三档预算
- ✅ **沙箱交付**：模型只给数据，隔离子进程渲染 Excel/PDF，平台独立校验入库，L2 审批发布，签名下载
- ✅ **可观测**：计费网关（微元整数账、append-only）、决策台账审计、Vue3 管理端八页
- ✅ **用户认证 JWT**：手写三段式零依赖，PBKDF2 口令，零信任身份注入（请求体自报 userId 无效）
- ✅ **用户端门户 + 管理端**：原生 JS 四页签工作台 / Vue3 vendored 管理面板，同源伺服零构建链

## 审批治理（Decision Gate）

写操作（建单等 L2 决策）必须持平台签发的一次性通行证，模型无法绕过：

```mermaid
sequenceDiagram
    participant A as agent（engine）
    participant M as MCP 工具（platform）
    participant L as 决策台账
    participant H as 人工审批
    A->>M: create_ticket（无 token）
    M->>L: 登记 pending 决策
    M-->>A: APPROVAL_REQUIRED + decision_id
    H->>L: approve → 签发 HMAC 通行证（绑工具名+参数摘要+过期+一次性）
    A->>M: create_ticket（approvalToken）
    M->>M: 验签 → 绑定校验 → 原子核销（防并发双花）
    M-->>A: CREATED + ticket_no
```

伪造 / 复用 / 篡改三类绕过全部被拒且业务表零写入；注册中心停用某工具后，platform 暴露面与 engine 工具面同步消失。

## 技术栈

| 侧 | 技术 |
|---|---|
| platform | Java 17 · Spring Boot 3.5 · Spring AI 1.1.8（MCP Server, streamable HTTP）· Resilience4j 2.2 · JdbcTemplate · PostgreSQL 16 |
| engine | Python 3.13 · LangGraph 1.2 / langchain 1.5 · langchain-mcp-adapters · Chroma（嵌入式向量）· bm25s + jieba · 百炼 text-embedding-v3 / gte-rerank-v2 · openpyxl / reportlab（沙箱内生成 Excel/PDF） |
| 模型 | 百炼 qwen-plus（主）→ qwen-flash（fallback）；DeepSeek 跨平台末跳已就绪待 key |
| 评测 | 自研程序判分器 + 线上同路 runner，run/case 落 platform 库（append-only）；单测 pytest（engine/tests）+ JUnit5（platform/src/test） |
| 基建 | PostgreSQL（双库）· Redis · uv · Maven · gh CLI · Docker Desktop（部署形态全栈 compose） |

## 仓库结构

```
agent-workbench/
├─ platform/          Java 平台后端（controller / service / gate / registry / eval / billing / auth；
│                     src/test JUnit；static/portal 用户门户 + static/admin Vue3 管理端）
├─ engine/            Python Agent 引擎（app/agent_factory.py 四 graph；app/rag、app/mcp、app/middleware、
│                     app/subagents、app/sandbox、app/deliverables；tests/ pytest；presets_custom/ YAML 自定义 preset）
├─ eval/              判分器 scorer.py + 线上同路 runner + 验收报告（只留证据链 14 份）
├─ data/              冻结语料 / 业务数据 CSV / 评测集（含 freeze.json 哈希）
├─ scripts/           启动、数据生成、灌库、各门禁验收与故障注入脚本
├─ infra/migrations/  V2–V10 SQL（评测存储 / 工单+台账+注册 / 业务库 / 取数工具注册 / 记忆 / 交付物 / 用户账号 / 停用位）
├─ docs/
│  ├─ wiki/           00–13 阶段导读（每阶段一篇，含踩坑与复跑法；12=部署形态、13=JWT 认证）
│  ├─ design/         设计决策档（阶段5设计 / 阶段6设计 / 评测集设计）
│  ├─ guide/          对外交付档（G7-一页数字表 / 演示脚本 / JD对照表）
│  ├─ diagrams/       23 张图解（HTML 可交互 + PNG，含推荐阅读顺序）
│  └─ samples/        真实产出的报告样本（xlsx / pdf，经审批发布）
├─ AGENTS.md          AI 协作公约（注释规范 / 决策纪律 / 架构红线）
└─ LICENSE            Apache-2.0
```

## 快速开始

前置：JDK 17、Python 3.12+（uv）、PostgreSQL 16（建 `opsintel_platform` / `opsintel_engine` 双库，执行 `infra/init-db.sql` 与 `infra/migrations/`）、Redis。

```powershell
# 1) engine 依赖与配置
cd engine; uv sync
copy .env.example .env    # 填 OPENAI_API_KEY（百炼）；可选 DEEPSEEK_API_KEY 启用跨平台末跳

# 2) 启动（Windows 中文路径/编码坑已固化进脚本，见 docs/wiki/01）
scripts/run-postgres.ps1  # 若 PG 未以服务运行
scripts/run-platform.ps1  # :8080
scripts/run-engine.ps1    # :2024（--n-jobs-per-worker 5 是硬约束）

# 3) 数据与验收
python scripts/gen_business_data.py     # 生成并灌入冻结业务库
python scripts/ingest_corpus.py         # 30 篇制度文档入库（批量重建索引）
scripts/g1-check.ps1; scripts/g2-check.ps1; scripts/g3-check.ps1
scripts/run-eval-v2.ps1                 # 183 题线上同路评测
scripts/run-g4.ps1                      # 双侧故障注入，出成功率/P95 表
```

### 部署形态：Docker 一条命令起全栈（与 dev 共存）

有 Docker Desktop（WSL2）时，不装本机 PG/Redis/JDK/Python 也能跑起整个系统：

```powershell
cd agent-workbench
copy engine\.env.example engine\.env   # 填 OPENAI_API_KEY（百炼）
docker compose up -d --build           # postgres + redis + platform + engine 四容器
# 制度语料入库（RAG 索引在 engine 卷里，initdb 只管 PG，需补这一步）：
$env:PLATFORM_URL = "http://127.0.0.1:18080"
python scripts/ingest_corpus.py        # 30 篇经容器 platform 上传口灌进 Chroma+BM25
# 门户 http://127.0.0.1:18080/portal/ · 管理端 http://127.0.0.1:18080/admin/ · 玩完 docker compose down
```

宿主端口刻意与 dev 形态错开（15432/16379/18080），两套可同时跑；建库→迁移→冻结业务数据在
postgres 首启时自动重放（`infra/docker-migrate.sh` + `docker-seed-business.sh`，数据与评测真值
逐字节一致）；engine 容器**不映射宿主端口**（红线：engine 不对外，SSE 只经 platform 代理）。
实测 up→四容器全 healthy 约 40 秒，容器栈真聊返回与 dev 相同的真值 331。境内网络首构若卡
BuildKit 拉基础镜像，先 `docker pull` 三个基础镜像再 build（排障实录见 wiki/12 §10.3）。
实现细节与排障链见 [wiki/12 §10](docs/wiki/12-deployment.md)。

### 访问入口

| 入口 | 地址 | 说明 |
|---|---|---|
| 用户端门户 | `http://127.0.0.1:8080/portal/` | 登录遮罩 + 对话 / 我的文档 / 交付物 / 会话历史四页签（单文件零构建原生 JS，与评测同路走 `/api/chat`） |
| 管理端 | `http://127.0.0.1:8080/admin/` | Vue3 八页：总览 / 决策台账 / 注册表启停 / 计费 / presets / 交付物 / 故障注入 / 用户管理 |
| 对话 API | `POST /api/chat`（SSE） | 需 JWT：先 `POST /api/auth/login` 拿 token，再带 `Authorization: Bearer <token>` |

**JWT 认证**（[wiki/13](docs/wiki/13-auth-jwt.md)）：身份由服务端从令牌解析注入，请求体自报 `userId` 无效（零信任）。演示账号 = `infra/migrations/V9__app_user.sql` 种子：alice/alice123、bob/bob123、carol/carol123、admin/admin123（**故意公开**，演示道具不是秘密）。更多账号由管理端「用户管理」页开户（需 admin 令牌；停用=登录被拒但历史数据完好，可逆）。dev 形态管理端页面本身无鉴权——本期 JWT 只覆盖 `/api/chat` 与 `/api/docs/**`，边界如实见 wiki/13 §2。

```powershell
# 4) 测试与实验
cd engine; uv run pytest                      # 54 用例（判分器/计费提取/YAML preset/切片器/文档解析11/沙箱逃逸6/并发加固7）
cd ..; cd platform; mvn -q test               # 18 用例（JWT 7 / 口令哈希 7 / 审批 digest 4）
python scripts/pg_checkpoint_demo.py          # PG checkpoint 落库演示（部署形态证据，不碰 dev）
python scripts/ablation_rrf_vs_dense.py       # RRF vs 纯 dense 消融（18 道 cite 题）
scripts/run-g5.ps1; scripts/run-g6.ps1        # 多智能体 / 沙箱交付验收
```

## 已建成能力与验收数字（门禁制，不按日期）

| 门禁 | 能力 | 验收数字 |
|---|---|---|
| G1 | 双服务骨架：SSE 流式对话 + 工具调用 + 会话持久化 | 重启后会话与工具历史完整恢复 |
| G2 | 混合检索 RAG（Dense+BM25+RRF+重排）+ 检索隔离 + 评测存储 | hit@5 = 1.0，faithfulness = 0.925，越权 20 条全空 |
| G3 | 业务工具经 MCP 暴露 + 工具注册中心 + 审批 Decision Gate | 13/13 断言：审批建单 / 三类绕过全拒 / 启停同步 |
| E1–E4 | **评测驱动**：冻结业务库 + 冻结 183 题评测集（14 能力组×3 通道，全程序判分）+ 7 个语义取数工具 + 认证注入 | 同标尺 before/after：**0.1257 → 0.9617**（23→176/183） |
| G4 | 双侧容错 + 故障注入 | 10/10 断言：DB_DOWN 成功率 1.00→0.00、熔断 OPEN、快速失败 P95 仍 115ms；主模型故障时自动换 qwen-flash **成功率仍 1.00** |
| G5 | 多智能体 + 记忆 + 上下文工程：4 个配置级 preset、2 同步子代理 + 1 异步研究 graph、跨会话记忆、offload/清理/摘要三档预算、skills 渐进披露 | 15/15 断言 + 重启后记忆 1/1；异步跑着前台 4.7s 不卡；preset 工具面 19/18/11（G5 验收时点）且记忆不串 |
| G6 | 沙箱交付：模型只给数据 → 隔离子进程渲染 Excel/PDF → 平台独立校验入库 → L2 审批发布 → 签名下载；2026-12-16 加固后隔离分两档（代码级五锁 + 部署容器级五行墙，wiki/10 §8） | **7/7 断言**（加固后复跑 g6-20261216-200659）：生成 22.2s、未发布/伪造令牌 403、批准后 sha256 一致、**产物含数据表与工具真值**、沙箱超时 75.2s 强杀引擎不崩、审计台账对账（成功笔 sha256 对上 + 超时失败入账） |
| G7 | 可观测与包装：计费网关（微元整数账）、Vue3 管理端、YAML 自定义 preset、PG checkpoint 落库演示、单测补齐、RRF vs 纯 dense 消融 | 单任务平均成本 **¥0.0097**（7 calls 实测）；pytest 30 + JUnit 18 全绿——**单测抓到 chunking 死代码真 bug**（修复后 30 篇语料切片逐字不变，零回归）；消融 delta=0 如实记录 |
| — | 用户认证 JWT（wiki/13）：登录 / PBKDF2 口令 / 手写三段式 JWT / 零信任注入 / 用户管理页 | 7+7 JUnit 安全用例钉死（alg=none、篡改、过期、异密钥全拒）；评测 183 题真登录重跑 **0.9617 零回退** |
| 阶段8 | 文档摄入增强（wiki/14）：上传白名单扩到 **md/txt/pdf/pptx/docx**（学生传老师课件做语料）；magic bytes 判型、PPT 演讲者备注提取、`【第N页】`页码锚引用溯源；解析在 engine（platform 只验身份/白名单/体积） | 8 页课件上传 chunks=4；问答终稿逐字含"【第3页】+ 1968 NATO"锚点；假 xlsx/坏 pdf 均 400 如实拒；E4 冒烟 8/8 + 全量 183 题 **0.9727**（败题与基线同一组已知残差，零回退） |
| — | 并发加固（wiki/14 §14.7）：上传并发闸 Semaphore(2)→429+Retry-After、BM25 重建互斥锁（宁慢勿假）、embedding 重试壳（耗尽 503 绝不空结果）、登录 5/分/IP + 上传 10/分/用户限流 | 并发冒烟 **7/7**：闸满第 3 请求 429、双线程重建 peak=1、登录第 6 次/上传第 11 次 429+Retry-After；pytest 54 + JUnit 49 全绿 |

评测集两处标尺缺陷（占比口径、相似指标身份）经裁决修正并重冻结，全过程留痕。

## 文档索引

| 文档 | 内容 |
|---|---|
| [docs/guide/G7-一页数字表.md](docs/guide/G7-一页数字表.md) | **一页数字表**：全部验收数字的唯一出处（带报告文件索引） |
| [docs/guide/演示脚本.md](docs/guide/演示脚本.md) | 3 分钟 demo：6 镜头 + 故障注入加映 |
| [docs/guide/JD对照表.md](docs/guide/JD对照表.md) | 六份 JD → 本仓模块与证据数字映射 |
| [docs/diagrams/](docs/diagrams/README.md) | **项目图解索引**：23 张图，每个代码文件夹一张（HTML 可交互 + PNG），含推荐阅读顺序 |
| [docs/design/](docs/design/) | 设计决策档：阶段5设计（多智能体/记忆/上下文）· 阶段6设计（沙箱交付）· 评测集设计（规格冻结与判分） |
| [docs/samples/](docs/samples/) | 真实产出的报告样本（Excel + PDF，经审批发布） |
| [AGENTS.md](AGENTS.md) | AI 协作公约（注释四层 / 决策纪律 / 架构红线） |

阶段导读（wiki）：

| 文档 | 内容 |
|---|---|
| [docs/wiki/00-mysql-to-postgres.md](docs/wiki/00-mysql-to-postgres.md) | MySQL→PG 对照与 checkpoint 原理 |
| [docs/wiki/01-windows-env-pitfalls.md](docs/wiki/01-windows-env-pitfalls.md) | Windows/PS5.1 环境坑全集（编码/端口/重载/坏包） |
| [docs/wiki/02-g1-acceptance.md](docs/wiki/02-g1-acceptance.md) | G1 验收与复跑 |
| [docs/wiki/03-rag-eval.md](docs/wiki/03-rag-eval.md) | RAG 链路与 G2 评测校准 |
| [docs/wiki/04-mcp-gate.md](docs/wiki/04-mcp-gate.md) | MCP + 审批 Gate + 注册中心（G3） |
| [docs/wiki/05-metric-definitions.md](docs/wiki/05-metric-definitions.md) | 业务指标口径（标准答案的 SQL 依据） |
| [docs/wiki/06-eval-v2.md](docs/wiki/06-eval-v2.md) | 183 题评测集与程序判分（E3） |
| [docs/wiki/07-eval-driven-e4.md](docs/wiki/07-eval-driven-e4.md) | 评测驱动取数通道（E4，before/after） |
| [docs/wiki/08-resilience.md](docs/wiki/08-resilience.md) | 双侧容错与故障注入（G4） |
| [docs/wiki/09-multiagent-memory.md](docs/wiki/09-multiagent-memory.md) | 多智能体 / preset 切换 / 记忆 / 上下文预算（G5） |
| [docs/wiki/10-sandbox-delivery.md](docs/wiki/10-sandbox-delivery.md) | 沙箱交付与审批发布（G6） |
| [docs/wiki/11-stage7-packaging.md](docs/wiki/11-stage7-packaging.md) | 计费 / 管理端 / 测试 / 消融与包装（G7） |
| [docs/wiki/12-deployment.md](docs/wiki/12-deployment.md) | 部署形态：dev / 部署 / 生产对照；Docker 全栈实现记录与排障（§10） |
| [docs/wiki/13-auth-jwt.md](docs/wiki/13-auth-jwt.md) | 用户认证 JWT：威胁模型（防/不防如实表）、PBKDF2、手写 JWT、零信任注入、评测同路真登录 |
| [docs/wiki/14-doc-ingest-phase8.md](docs/wiki/14-doc-ingest-phase8.md) | 阶段8 文档摄入增强：多格式课件上传、magic bytes 判型、页码锚引用、职责边界修复 |

## 已知边界（如实记录）

- 场景数据是 mock（冻结业务库 + 30 篇制度语料），但**工程与数字是真的**：所有验收数字可复跑复现。
- 沙箱隔离分两档（2026-12-16 加固）：dev=进程级七条 + 代码级加固（Excel 公式拆弹 / PDF 动作扫描 / 资源墙 / 并发闸 / 审计台账），部署形态=容器级五行墙（no-new-privileges / cap_drop ALL / pids_limit / mem_limit / read_only）；**不声称内核级隔离**（无 gVisor/seccomp）。详见 [docs/wiki/10-sandbox-delivery.md](docs/wiki/10-sandbox-delivery.md) §8。
- dev 形态管理端页面与部分只读 API 无鉴权（JWT 只覆盖 `/api/chat`、`/api/docs/**`、`/api/admin/**`）；`/api/threads/**` 知道 tid 可读。
- 限流与入库并发闸都是**单副本前提**的进程内实现（内存固定窗 / Semaphore），多副本上线须迁 Redis；令牌无 refresh/吊销（ttl 12h，退出=清客户端）。
- RRF vs 纯 dense 消融 delta=0（30 篇语料下 BM25 腿无增量），如实记录不硬凹。
- 部署镜像里 engine 跑的仍是 `langgraph dev` 服务器（官方 langgraph-api 生产镜像需 LangSmith 授权，超出教学项目范围）；无 CI/CD、多副本、负载均衡。

## License

[Apache License 2.0](LICENSE) © 2026 OpsIntel agent-workbench authors
