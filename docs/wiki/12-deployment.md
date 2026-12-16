# 12 · 部署形态：dev / 部署 / 生产，以及 Docker 的真实位置

> 阶段：跨阶段（部署视角收口）｜ 触发：用户问"怎么部署，要装 Docker 吗"（2026-12-15）
> 裁决依据：checkpoint 形态裁决 m00876、AGENTS §4/§9 红线、docker-compose.yml 头注释"仅部署参考"。

## 0. 一句话结论

**Docker 不是必装，但部署形态已于 2026-12-16 真实现（§10）。** 本项目 dev 形态（三个常驻脚本）能跑通全部 G1–G7 验收、23 张图的链路和管理端；
唯一属于"部署形态"的差异点（engine checkpoint 落 PG）已由 `scripts/pg_checkpoint_demo.py` **独立证明**。
现在的 `docker-compose.yml` 是**全栈四容器**（postgres+redis+platform+engine，两个 Dockerfile 多阶段构建），
一条 `docker compose up -d --build` 起完整系统，端口与本机 dev 错开共存。

## 1. 三种形态对照

```
┌────────────┬──────────────────────────┬─────────────────────┬───────────────────┐
│   形态      │ engine :2024             │ platform :8080      │ checkpoint 落点    │
├────────────┼──────────────────────────┼─────────────────────┼───────────────────┤
│ dev（现在） │ langgraph dev            │ run-platform.ps1    │ .langgraph_api/   │
│            │ （inmem runtime，         │ （compile+java -cp， │ *.pckl 刷盘        │
│            │  POSTGRES_URI 被忽略）    │  等价 jar）          │ （重启可恢复，G1   │
│            │                          │                     │  断言3 验的就是它） │
├────────────┼──────────────────────────┼─────────────────────┼───────────────────┤
│ 部署形态    │ langgraph-api 官方镜像    │ mvn package → jar   │ PG 落库            │
│（单机容器化）│ （读 POSTGRES_URI →      │ 或容器镜像           │ （checkpoints 等   │
│            │  checkpoint 落 PG）      │                     │  四张物理表）       │
├────────────┼──────────────────────────┼─────────────────────┼───────────────────┤
│ 生产        │ langgraph-api 镜像多副本  │ jar/镜像 + 反代 TLS  │ 托管 PG + 备份     │
│            │ + 托管 PG/Redis          │ + 鉴权（dev 管理端   │                   │
│            │                          │  无鉴权，别直接上）   │                   │
└────────────┴──────────────────────────┴─────────────────────┴───────────────────┘
基础设施：dev=原生 PG16（F:\devtools，run-postgres.ps1 非服务）+ Windows Redis 服务；
         部署/生产=docker-compose.yml（PG16+Redis7）或云托管。
```

> **实现落点注记（2026-12-16，§10）**：本仓实现的"部署形态"= 表中第二列，唯一如实偏差是
> engine 容器内跑的仍是 `langgraph dev` 服务器（inmem runtime + .pckl 卷），**不是**官方
> langgraph-api 生产镜像——后者由 `langgraph build` 产出且需 LangSmith 授权，超出教学项目边界。
> 容器化的价值主张不变：一条命令复现全栈、环境零污染、与 dev 形态共存。

## 2. 为什么 dev 不指向 PG（红线复盘）

- 公开 dev 服务器**固定 inmem runtime**：`POSTGRES_URI` 设了也被忽略，`DATABASE_URI` 会被覆写成
  `:memory:`；graph 自绑 checkpointer 会被 langgraph-api 直接拒绝（"persistence handled
  automatically by the platform"）。这是阶段1 排查链实测出来的，不是猜的（wiki/01 第5节）。
- 所以部署形态的证据走**独立脚本**：`scripts/pg_checkpoint_demo.py`（AGENTS §9：两形态并存不互改）。
  链路：独立连接串（`CHECKPOINT_DATABASE_URI`，兜底 `RULES_DATABASE_URI`——因为 dev 会覆写
  `DATABASE_URI`）→ `PostgresSaver.setup()` 幂等建四表 → echo graph 写一条 → **全新连接**
  `get_tuple` 恢复 2 条消息 → 数 `checkpoints`/`checkpoint_blobs` 物理行数当硬证据。
- 复跑（需先预灌 engine/.env，PG 在跑）：
  `uv run --project engine python scripts/pg_checkpoint_demo.py` → 末行 PASS。

## 3. 旧版基础设施 compose 的三个坑（历史记录，2026-12-16 已被 §10 新版化解）

> 本节描述的是**旧版** docker-compose.yml（仅 postgres+redis，端口直映 5432/6379）。新版全栈
> compose 用错位端口 15432/16379/18080 化解坑①②，用 initdb 自动重放迁移+灌数化解坑③。原表保留作排障史证。

compose 内容（19 行）：`postgres:16`（口令 opsintel，挂 `./infra/init-db.sql` 首启自动建双库，
数据卷 pgdata）+ `redis:7`，端口映射 5432/6379。

| 坑 | 现象 | 解法 |
|---|---|---|
| ① :5432 已被原生 PG 占用 | `docker compose up` 报端口 bind 失败 | 先停 `run-postgres.ps1` 的常驻 job（job_kill 后确认 5432 FREE），或把映射改 `5433:5432` |
| ② :6379 已被 Windows Redis 服务占用 | 同上 | 停 Redis 服务或改映射 |
| ③ 容器库 ≠ 本机库 | compose 起来的 PG 是**空库**（pgdata 卷与 F:\devtools\...\data 无关） | 迁移 V2–V7 要重放：`docker exec -i <容器> psql -U postgres -d opsintel_platform` 逐个执行 infra/migrations/*.sql（V7 目标是 opsintel_engine 库） |

体验完 `docker compose down`（保数据）或 `down -v`（连 pgdata 卷一起清）。

## 4. Docker Desktop 安装步骤（Windows，用户自行执行版）

1. **管理员** PowerShell：`wsl --install`（装 WSL2 + 默认 Ubuntu）→ **重启电脑**。
2. `winget install -e --id Docker.DockerDesktop` → 启动 Docker Desktop，首次同意条款，
   后端选 WSL2（默认）。
3. 验证：`docker --version`、`docker compose version`、`docker run hello-world`。
4. 可选：在 agent-workbench 目录 `docker compose up -d` 体验部署形态基础设施（先看 §3 三坑）。
5. 代理提示：本机系统代理 127.0.0.1:7897；拉镜像慢/失败时在 Docker Desktop
   Settings → Resources → Proxies 配同一代理，或配国内镜像加速器。

## 5. 内存注意事项（2026-12-15 实测，不是估计）

- 总量 15.8GB（物理内存条，固定）；当时可用仅 **2.0GB**，`Memory Compression` **3.09GB**
  ——系统已在压缩内存硬撑。大头：豆包 1.2GB、浏览器族 ~1.9GB、WorkBuddy 0.74GB、微信 0.35GB；
  项目本身（PG 0.27 + Java + Python）约 1.3GB，不背锅。
- Docker Desktop + WSL2 常驻吃 2–4GB，装它前后按这个姿势：
  1. 装/用之前关掉不用的大应用（豆包/微信/多余浏览器，立腾 2–3GB）；
  2. 写 `%UserProfile%\.wslconfig` 给 WSL2 设上限：`[wsl2]` + `memory=3GB`；
  3. 用完 Docker Desktop 托盘图标 → **Quit**，内存立刻全还；
  4. 别让 Docker 与 IDEA+PyCharm（各 0.7–0.9GB）长期同时常驻。
- 一劳永逸 = 加内存条（硬件），非必需。

## 6. 生产部署叙事（面试答法）

- 一句话版："本地 dev 形态迭代；部署形态的关键差异——engine checkpoint 落 PG——我用独立脚本验证过
  （setup 建表 → 写入 → **全新连接**恢复 → 数物理行），容器化的 compose 文件即插即用；生产上
  托管 PG/Redis + langgraph-api 镜像 + platform jar/镜像 + 反代 TLS，MCP/REST+契约头/SSE 代理
  三契约不变。"
- 追问"为什么不直接 Docker 开发"：Windows 本机无 Docker 环境，dev 热迭代更快；部署差异用证据覆盖，
  不为形态付容器常驻的内存成本（本机 15.8GB 且 IDE 常驻）——这是范围判断，不是能力缺口。

## 7. 边界（没做的，如实）

- ~~没构建 engine/platform 的生产镜像~~ → **2026-12-16 已构建**（§10）：platform 多阶段 Maven→JRE、engine python:3.12-slim+uv。仍如实的边界：engine 镜像内跑 `langgraph dev`（官方 langgraph-api 生产镜像需 LangSmith 授权）；镜像无签名/无漏洞扫描。
- 没有 CI/CD、多副本、负载均衡、监控告警。
- 管理端 `/admin/` dev 形态**除用户管理外无鉴权**，生产必须加认证再暴露（容器栈同样，18080 别裸奔公网）。

## 8. Docker/WSL2 安装排障链（2026-12-15 实测，全程证据在案）

症状起点：Docker Desktop 首启报 "Virtual Machine Platform is not enabled"。排查链（每步都有实测证据）：

1. **功能账目 vs 实物**：`dism /online /get-featureinfo` 两功能均"已启用"，但
   `Test-Path C:\Windows\System32\vmcompute.exe` = False、`Get-Service vmcompute` 不存在
   → DISM 的"已启用"是**账目状态**，载荷没落盘不能信它，验文件才算数。
2. **hypervisor 开关**：`bcdedit /enum "{current}"`（PowerShell 里花括号必须加引号；裸写
   `current` 报"指定的项类型无效"）无 `hypervisorlaunchtype` 行 → `bcdedit /set hypervisorlaunchtype auto`
   + 重启；`Win32_ComputerSystem.HypervisorPresent` False→True 证实生效。
   （启用 VMP 功能**不会**自动写这一行，DISM 路径的已知行为。）
3. **真凶=挂起修复队列**：`sfc /scannow` 首跑拒跑："有一个系统修复处于挂起状态，需要重新启动才能
   完成该修复" → 之前每轮 enable/disable 攒的挂起队列一直堵在后面，新载荷全被顶住不落盘。
   重启让它落地（`C:\Windows\WinSxS\pending.xml` 消失）→ **vmcompute.exe 与服务同时到位**，
   `wsl --status` 虚拟化报错消失，Docker Engine running。
4. **拉镜像失败是另一件事**：`registry-1.docker.io` 直连超时 + 代理软件重启后没开（7897 未监听）。
   解：开代理软件 + Docker Desktop → Settings → Resources → Proxies → Manual proxy
   `http://127.0.0.1:7897`。Docker 本体运行不需要代理。
   实测补充（2026-12-15 17:09）：代理软件开着时会写 Windows 系统代理
   （HKCU Internet Settings `ProxyEnable=1`、`ProxyServer=127.0.0.1:7897`），
   Docker Desktop 代理页默认 **System proxy** 就直接吃到了，**无需切 Manual**；
   `docker run --rm hello-world` 一次拉通（amd64）。即：只有"代理软件没开"或
   "它不写系统代理"两种情况才需要 Manual 兜底。
5. **连带效应**：同一次挂起修复落地把 `postgresql-x64-16` 服务注册也修复了 → PG 改服务化承载
   （wiki/01 §9）。一次系统修复同时改变两个"当时实测"的环境事实。

复用要点：遇到"功能已启用但组件不工作"，按 **账目(dism) → 实物(Test-Path/Get-Service) →
开关(bcdedit) → 挂起队列(pending.xml/sfc 拒跑)** 四层查；每层都有独立验证命令，别跳层猜。

## 9. Docker 在本项目的定位 + 上手演练（2026-12-15 实测）

**四个用途**：① 别人/换机一条命令复现环境（`docker compose up -d` 起 PG+Redis，不用装 Windows 版）；
② 部署形态体验（生产里 langgraph-api 镜像+PG checkpoint 的形态；本项目 dev 不依赖）；
③ 零安装试用任意软件（容器删掉系统零残留，镜像缓存留 F:\Docker 秒起）；
④ 面试叙事（"开发期为什么不用 Docker"=当时机器没有+dev 形态裁决 m00876；沙箱隔离两档、部署形态已有容器级五行墙，AGENTS §8）。
**不用它做**：日常三服务（PG=Windows 服务、platform/engine=后台 job）、沙箱隔离（进程级七条）、
生产镜像构建（未做，§7 边界）。

**演练实录**（安全端口 5433，不碰本机 5432 服务）：
`docker run -d --name pg-demo -p 5433:5432 -e POSTGRES_PASSWORD=opsintel postgres:16`
→ 本机 psql 连 5433 应答 `PostgreSQL 16.16 (Debian …)`（Linux 内核里的 PG）；
`docker exec pg-demo hostname` = 容器 ID `be33221bd33a`、`pg_database` 仅 3 个（空库，与本机双库对照）；
本机 5432 服务 `tool_registry=10` 不受影响 → `docker rm -f pg-demo` 删除，系统零残留，
镜像缓存保留（postgres:16 667MB / hello-world 25.9kB，在 F:\Docker vhdx）。
踩坑：PS5.1 把中文 SQL 字面量按 GBK 传给 psql 报 `invalid byte sequence for encoding "UTF8"`→演练 SQL 全 ASCII。

**compose 使用注意（历史，已被 §10 新版取代）**：旧版 docker-compose.yml 映射 5432/6379，与本机 PG 服务/Redis 服务**端口冲突**；
新版全栈 compose 端口错位（15432/16379/18080），**无需再停本机服务**。数据在容器卷里，down 默认不删卷（`-v` 才删）。

**命令小抄**：`docker ps`/`ps -a` 看在跑/看全部；`images` 看缓存；`run -d --name X -p 外:内 -e 键=值 镜像`
起容器；`exec X cmd` 进容器执行；`logs X` 看日志；`rm -f X` 删容器；`compose up -d/down` 一套起/收。

## 10. 部署形态 Docker 化实现记录（2026-12-16，全程实测）

> 触发：用户裁决"录频的动作不需要，Docker 部署需要实现"。目标不是"写个 Dockerfile 摆着"，
> 而是 `docker compose up -d --build` 后**端到端真跑通**：登录→聊天→工具真值→计费落库全链验证。

### 10.1 交付物清单

| 文件 | 职责 | 关键设计 |
|---|---|---|
| `platform/Dockerfile` | Spring Boot 主后端镜像 | 多阶段：maven:3.9-eclipse-temurin-17 编译 fat jar → eclipse-temurin:17-jre 运行；先 COPY pom 单独拉依赖（层缓存：改代码不重下几百 MB 依赖） |
| `platform/settings-docker.xml` | 容器内 Maven 配置 | 阿里云 public 镜像（宿主 settings.xml 指 F:\devtools 是 Windows 路径，容器用不了；构建不依赖代理） |
| `platform/.dockerignore` | 构建上下文瘦身 | 排 `target/`（几百 MB 本地产物） |
| `engine/Dockerfile` | LangGraph 引擎镜像 | python:3.12-slim + pip 装 uv（阿里云源）；`uv sync --frozen --no-dev --no-install-project`（项目无 build-system，代码从工作目录 import）；WORKDIR=/app/engine 必须与仓库层级一致（store.py 向上三级推导 ENGINE_DIR，.chroma/.bm25/.langgraph_api 卷才挂得对）；CMD 带 `--n-jobs-per-worker 5 --no-browser --no-reload --host 0.0.0.0` |
| `engine/.dockerignore` | **防密钥进镜像层** | 排 `.env`（真实 API key）、`.chroma/ .bm25/ .langgraph_api/`（本机 dev 产物）——镜像层一旦含密钥，删文件也留在历史层 |
| `infra/docker-migrate.sh` | 容器库迁移重放 | initdb 02-：显式列 V2→V10 九个文件钉死顺序（字母序会把 V10 排在 V2 前）；V7 灌 opsintel_engine 库（数据归属红线）；不用 Flyway（无该依赖，且两个 V8 同号文件会被 Flyway 拒绝） |
| `infra/docker-seed-business.sh` | 冻结业务数据灌库 | initdb 03-：psql `\copy` 从挂载的 `data/business/*.csv` 灌四表——CSV 是 E1 冻结产物（seed=20261205）且已入 git，任何人 clone 后容器数据与评测真值逐字节一致 |
| `docker-compose.yml`（重写） | 全栈四容器编排 | 见 10.2 |
| `application.yml`（微改） | 连接串可注入 | datasource url/username/password 与 engine.base-url 加 `${ENV:默认值}` 占位——dev 零影响（不设 env 走原默认值），容器侧经 environment 覆写 |

### 10.2 compose 编排要点（每条都有理由）

- **端口错位共存**：15432/16379/18080（宿主）——不占本机 PG 服务 5432、Redis 6379、dev platform 8080，两套形态可同时跑（旧版三坑之首从此消失）。
- **engine 无 ports 映射**（红线"engine 不对外"在容器网络的表达）：platform 走内网 `http://engine:2024`；`docker compose ps` 里 engine 只显示 `2024/tcp`（expose 非 publish）。
- **environment 覆写 .env**（compose 里 environment 优先级高于 env_file）：`PLATFORM_BASE_URL=http://platform:8080`、`PLATFORM_MCP_URL`、`RULES_DATABASE_URI`（缺失即 RuntimeError）、`REDIS_URI=redis://redis:6379/0`（.env 的 127.0.0.1 在容器网络指向容器自己）；显式清空 `HTTP_PROXY/HTTPS_PROXY` + `NO_PROXY` 含服务名（防 Docker Desktop 注入代理劫死内网互访；模型走境内 DashScope 直连不需要代理）。
- **就绪序**：postgres/redis healthy → platform healthy → engine 启动（engine 起来就连 MCP/注册表/记忆库，顺序反了会空转报错）；platform 的 `JAVA_TOOL_OPTIONS=-Xmx512m`（.wslconfig 限 WSL2 3GB，JVM 默认按宿主内存 1/4 估算会超配）。
- **健康检查三种探针**（按镜像里有什么工具选）：postgres=pg_isready；platform=`bash -c 'echo > /dev/tcp/127.0.0.1/8080'`（temurin JRE 镜像无 curl/wget；Tomcat 上下文就绪后才监听端口，TCP 可连≈应用就绪）；engine=python urllib 打 `/ok`。
- **五个命名卷**：pgdata / artifacts（交付物，容器重建不丢已发布产物）/ chroma / bm25 / checkpoints（.langgraph_api，裁决 m00876 的 dev 落盘形态在容器里的等价物）。

### 10.3 排障实录（当天两个真坑）

1. **BuildKit 解析基础镜像元数据直连 auth.docker.io 失败**（`failed to fetch anonymous token ... connectex`），而同一时刻 `docker pull` 走代理正常——daemon 拉镜像与 BuildKit 元数据解析走的路径不同，Docker Desktop 重启后 System proxy 只对 daemon 生效稳定。解法：**预拉基础镜像**（`docker pull maven:3.9-eclipse-temurin-17 eclipse-temurin:17-jre python:3.12-slim`）后 BuildKit 直接用本地镜像，不再触网。教训：拉不动先分清是 daemon 还是 buildkit 在报错。
2. **首版 up 后聊天查不到 331**：V4 迁移只建表不灌数（业务数据是 `scripts/gen_business_data.py` 灌的，且其连接串写死 127.0.0.1:5432 够不着容器的 15432）。解法不选"改生成器"而选 **initdb 第三步从冻结 CSV `\copy`**——CSV 已入 git 且哈希冻结，可复现性更强（生成器重跑虽同 seed 确定性一致，但多一个 Python 依赖环节）。

### 10.4 端到端验收数字（全实测，非声称）

| 断言 | 结果 |
|---|---|
| `docker compose build`（依赖走阿里云镜像） | EXIT=0，两镜像产出，约 6 分钟（基础镜像已预拉） |
| `docker compose up -d` → 四容器全 healthy | **16–33 秒**（postgres 首启含建库+9 迁移+4 CSV 灌数） |
| 容器库数据 | inventory_snapshot=**4500**（30天×3仓×50SKU）· orders=**5000** · sku=50 · tool_registry=10 · app_user=4 · agent_rules 表在 opsintel_engine 库 |
| `GET :18080/actuator/health` | `{"status":"UP"}` |
| `GET :18080/portal/` | HTTP 200（38599 字节） |
| alice 真登录 | HTTP 200，userId=u_ops_alice，token 192 字符 |
| 真聊天"华东仓 SKU-001"（SSE 过容器栈+DashScope 真调模型） | 终稿逐字 **"WH-EAST SKU-001 在 2026-12-05 库存=331 件"**；事件流 thread/metadata/messages·partial/complete 与 dev 形态一致 |
| 计费落容器库 | billing_usage 2 行 qwen-plus（in=4872/4977，costMicros=4017+4051=**8068 微元≈¥0.008**） |
| dev 形态不受影响 | 8080/2024/5432/6379 全部仍由宿主进程持有；engine 容器仅 expose 无宿主映射 |
| RAG 语料入容器栈（补 initdb 不管索引的缺口） | `$env:PLATFORM_URL="http://127.0.0.1:18080"; python scripts/ingest_corpus.py` → 30 篇入库、BM25 批量重建 1 次 30 chunks；真 RAG 聊天检索到 DOC-001/002/006 并逐字引用数值（ingest_corpus.py:14 地址改为 PLATFORM_URL 环境变量可覆盖，默认仍 8080） |

### 10.5 使用与复位

```powershell
cd agent-workbench
docker compose up -d --build     # 起全栈（首次约 6 分钟构建，之后秒级）
# 制度语料入库（RAG 索引在 engine 卷里，首启为空，initdb 只管 PG）：
$env:PLATFORM_URL = "http://127.0.0.1:18080"
python scripts/ingest_corpus.py  # 30 篇经容器 platform 上传口灌进 Chroma+BM25（约 1 分钟）
# 门户 http://127.0.0.1:18080/portal/  管理端 http://127.0.0.1:18080/admin/
docker compose logs -f engine    # 看日志
docker compose down              # 收（保数据卷）
docker compose down -v           # 收+清卷（下次 up 重新建库灌数，约 40 秒）
```

边界重申：18080 只对本机演示负责，别裸奔公网（管理端除用户管理外无鉴权）；内存紧张时先 `docker compose down` 再干别的（WSL2 上限 3GB 见 §5）。
