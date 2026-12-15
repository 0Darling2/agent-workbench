# 01 Windows 中文环境坑清单（G1 期间实测）

本机 = 中文 Windows + 非管理员终端 + 项目路径含中文（`F:\develop\Agent项目`）。
以下每条都真实炸过；绕法已固化进 `scripts/`，改启动方式前先读这页。

## 1. 终端其实是 Windows PowerShell 5.1（不是 pwsh 7）
- 现象：UTF-8 无 BOM 的 .ps1 中文变乱码、报"字符串缺少终止符"。
- 绕法：**所有 .ps1 保存为 UTF-8 带 BOM**（write/edit 工具默认无 BOM，写完要补）。
- 连带：`Invoke-WebRequest` 非交互模式必须 `-UseBasicParsing`；中文请求体要
  `[System.Text.Encoding]::UTF8.GetBytes($body)` 显式转字节（否则按 GBK 发）；
  `mvn -Dkey=value` 参数要加引号 `"-Dkey=value"`（5.1 会拆参）。

## 2. GBK 默认编码 vs UTF-8 文件
- 现象：`langgraph dev` 读 langgraph.json 报 `UnicodeDecodeError: 'gbk' codec can't decode byte 0xae`。
- 绕法：`PYTHONUTF8=1`（已 setx 用户级；启动脚本里再显式设一次）。
- 现象：structlog 彩色控制台报 `SystemError: ConsoleRenderer with colors=True on Windows requires the colorama package`。
- 绕法：engine 依赖加 `colorama`（已 uv add）。

## 3. Maven spring-boot:run 在中文路径下 fork 失败
- 现象：类文件明明在 target/classes，fork 子 JVM 仍 `ClassNotFoundException: com.opsintel.platform.PlatformApplication`；
  设 MAVEN_OPTS=-Dfile.encoding=UTF-8 无效。
- 绕法：`scripts/run-platform.ps1` = mvn compile + dependency:build-classpath 导出 cp.txt + 直接 `java -cp` 启动。
  IDEA 里直接跑主类不受影响（不走 Maven fork）。

## 4. 非管理员终端 + EDB 安装器残留
- 现象：`pg_ctl register` 报 `could not open service manager`（建服务要管理员）；
  EDB 安装器收尾残留进程曾把已注册的服务弄消失（安装日志与 SCM 状态不一致）。
- 开发期绕法：不起服务，直接 `pg_ctl start -D F:\devtools\PostgreSQL\16\data -l F:\devtools\pg-dev.log -w`。
  **日志必须放可写目录**：安装目录对当前用户只读（RX），放里面报 Access is denied。
- 要开机自启/服务化：管理员终端跑一次
  `pg_ctl register -N postgresql-x64-16 -U "NT AUTHORITY\NetworkService" -D F:\devtools\PostgreSQL\16\data`。
- 数据目录 ACL 已给当前用户 F，非管理员可读写 ✔。

## 5. 公开 dev 服务器 checkpoint 只落本地文件，PG 落库属部署形态（最终结论）
- 现象链：G1 断言 3 原写"PG checkpoints 表有行"→ 实测全版本公开 `langgraph dev` 固定 inmem runtime。
- 逐条排除（都实测过）：
  1. `--runtime-edition postgres`（内部 cli 旗标）依赖 `langgraph-runtime-postgres`，**公开 PyPI 无此包**（只随部署镜像发）；
  2. graph 自绑 `PostgresSaver` → langgraph-api 加载期直接 ValueError 拒绝（"persistence handled by platform"）；
  3. `POSTGRES_URI` 环境变量只对部署形态生效，inmem runtime 忽略它；
  4. `DATABASE_URI` 被 dev 覆写成 `:memory:`，graph 里读它必炸 `missing "=" after ":memory:"`。
- dev 形态真持久化在哪：`engine/.langgraph_api/*.pckl`（PersistentDict 每 10s 刷盘，见
  `langgraph_runtime_inmem/_persistence.py`），重启可恢复 → **G1 断言 3 改验重启恢复**（用户裁决 m00876）：
  `scripts/g1-check.ps1`（断言1+2+记 thread id）→ 重启 engine → `scripts/g1-recovery.ps1`（history 含旧对话）。
  PG 落库留阶段 7 部署形态（Docker langgraph up 或云）再验。教材同款约定（其 wiki"生产落 DATABASE_URI"指部署）。
- 版本钉死 langgraph-api==0.12.5 / cli[inmem]==0.4.31 =教材仓库uv.lock 同版（教材对齐；0.12.5 有 EOL 警告，
  本地学习项目可接受，阶段 7 包装时再议升级）。
- 连带坑：`langgraph-checkpoint-postgres` 只带纯 Python psycopg，Windows 无 libpq →
  `ImportError: no pq wrapper available`；必须 `uv add "psycopg[binary]"`（探针直连建表曾靠它跑通）。

## 6. winget 断流留同长度坏包
- 现象：下载卡 0B/s 被 kill 后，临时包长度与服务器一致但 SHA256 不符（续传补出了坏字节）。
- 教训：长度相等 ≠ 完整；安装包必须 SHA256 对 winget manifest
  （PG16.16 = DD526F2D32C9ACC1CB54DEE8D7265E7B8E12519934731201DF13EB0C2C58E128）。
- EDB 解包含 pgAdmin 数万小文件，分钟级属正常，别误判失败重复装（会双安装器互踩）。

## 7. 后台 job 结束会整树回收子进程 → PG 要常驻 job 守住
- 现象：`pg_ctl start` 起好的 postgres，在调用终端 job 结束后某刻 `postmaster.pid` 丢失→立即关闭
  （data/log 里"由于数据目录锁文件无效，正在执行立即关闭"）。
- 绕法：`scripts/run-postgres.ps1` = pg_ctl start -w 后 `Wait-Process -Name postgres` 阻塞常驻；
  以**后台 job** 跑它，job 活着 = 数据库活着。engine/platform 同理都是常驻后台 job。
- 重启机器后顺序：run-postgres → run-engine → run-platform（Redis 是 Windows 服务自启）。
- **2026-12-15 更新**：PG 已改由 Windows 服务承载（见 §9），本节"常驻 job 守 PG"退为备用手段。

## 8. langgraph dev 自动重载死循环 + 孤儿进程占端口（阶段 2 首跑 500 的环境根因）
- 现象：engine 日志每 10s 一条 "N changes detected"→Reloading；HTTP 请求打在重载间隙的旧字节码上
  （traceback 行号指向**注释行**= bytecode 与源码不同步的铁证）。
- 根因：inmem runtime 每 10s 刷盘 `engine/.langgraph_api/*.pckl`（`_persistence.py:17`），
  watchfiles 把数据文件误判为代码变更 → 无限重载。
- 绕法：`scripts/run-engine.ps1` 加 `--no-reload`（cli.py:442 有此开关）；改代码手动重启脚本。
- 连带坑 1：job_kill 只杀父进程时 uvicorn 子进程成孤儿，socket 处于 **Bound** 状态占着 2024
  （`Get-NetTCPConnection -State Listen` 查不到！要去掉 State 过滤查全部状态）→ 新进程 bind 10048。
  排查：`Get-NetTCPConnection -LocalPort 2024` 全状态 + `Get-Process python*` 对 StartTime/Path 杀孤儿。
- 连带坑 2：异常退出遗留 `.langgraph_checkpoint.N.pckl.tmp`，下次 shutdown `shutil.move` 必炸
  `FileExistsError [WinError 183]`；重启前清 `engine/.langgraph_api/*.tmp`。

## 9. PG 的 Windows 服务"失而复得"与双主人冲突（2026-12-15）
- 旧结论（§4/§7）："SCM 无服务，只能用户态 pg_ctl + 常驻 job 守"。2026-12-15 重启后发现
  **服务 `postgresql-x64-16` 存在且 Automatic**：开机自启占了 5432（data/log 16:41 日志为证），
  `run-postgres.ps1` 撞车上报 `could not start server`（bind 失败）；服务随后又变 Stopped 且
  系统事件日志无任何停止记录（死因不明，如实记）。
- 裁决：服务当**唯一主人**（开机自启、不怕重启收割；今天所有事故的起点正是常驻 job 被重启杀掉）；
  `run-postgres.ps1` 降级为"服务不在时的备用手段"。起停：`net start postgresql-x64-16` /
  `net stop postgresql-x64-16`；状态：`Get-Service postgresql-x64-16`。
  数据目录/口令不变：F:\devtools\PostgreSQL\16\data、postgres/opsintel。
- 服务为何"失而复得"：同日的 sfc/挂起修复队列落地时把服务注册一并修复（见 wiki/12 §8 排障链）。
- 教训：**环境事实会被系统修复改变**。AGENTS/wiki 里"当时实测"的结论在经历大系统变动
  （重启/修复/安装）后要重新核验，别把快照当永恒；核验成本只要一条 `Get-Service`。