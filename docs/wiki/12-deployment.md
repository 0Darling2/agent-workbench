# 12 · 部署形态：dev / 部署 / 生产，以及 Docker 的真实位置

> 阶段：跨阶段（部署视角收口）｜ 触发：用户问"怎么部署，要装 Docker 吗"（2026-12-15）
> 裁决依据：checkpoint 形态裁决 m00876、AGENTS §4/§9 红线、docker-compose.yml 头注释"仅部署参考"。

## 0. 一句话结论

**Docker 不是必装。** 本项目 dev 形态（三个常驻脚本）能跑通全部 G1–G7 验收、23 张图的链路和管理端；
唯一属于"部署形态"的差异点（engine checkpoint 落 PG）已由 `scripts/pg_checkpoint_demo.py` **独立证明**，
不需要 Docker。装 Docker 只服务两件事：体验 `docker compose` 起基础设施、预演生产容器化——按 §5 的
"腾内存姿势"装即可。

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

## 3. docker-compose.yml 用法与三个坑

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

- 没构建 engine/platform 的生产镜像（无 Dockerfile；langgraph-api 镜像属 `langgraph build` 产物，留待真部署时做）。
- 没有 CI/CD、多副本、负载均衡、监控告警。
- 管理端 `/admin/` dev 形态**无鉴权**，生产必须加认证再暴露。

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
④ 面试叙事（"开发期为什么不用 Docker"=当时机器没有+dev 形态裁决 m00876；沙箱不声称容器级隔离 AGENTS §8）。
**不用它做**：日常三服务（PG=Windows 服务、platform/engine=后台 job）、沙箱隔离（进程级七条）、
生产镜像构建（未做，§7 边界）。

**演练实录**（安全端口 5433，不碰本机 5432 服务）：
`docker run -d --name pg-demo -p 5433:5432 -e POSTGRES_PASSWORD=opsintel postgres:16`
→ 本机 psql 连 5433 应答 `PostgreSQL 16.16 (Debian …)`（Linux 内核里的 PG）；
`docker exec pg-demo hostname` = 容器 ID `be33221bd33a`、`pg_database` 仅 3 个（空库，与本机双库对照）；
本机 5432 服务 `tool_registry=10` 不受影响 → `docker rm -f pg-demo` 删除，系统零残留，
镜像缓存保留（postgres:16 667MB / hello-world 25.9kB，在 F:\Docker vhdx）。
踩坑：PS5.1 把中文 SQL 字面量按 GBK 传给 psql 报 `invalid byte sequence for encoding "UTF8"`→演练 SQL 全 ASCII。

**compose 使用注意**：docker-compose.yml 映射 5432/6379，与本机 PG 服务/Redis 服务**端口冲突**；
要体验先管理员 `net stop postgresql-x64-16`（Redis 服务同名停），`docker compose up -d` 玩完
`docker compose down` 再 `net start` 回来。数据在容器卷里，down 默认不删卷（`-v` 才删）。

**命令小抄**：`docker ps`/`ps -a` 看在跑/看全部；`images` 看缓存；`run -d --name X -p 外:内 -e 键=值 镜像`
起容器；`exec X cmd` 进容器执行；`logs X` 看日志；`rm -f X` 删容器；`compose up -d/down` 一套起/收。
