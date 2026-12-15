# 开发期启动 PostgreSQL 的**备用手段**（2026-12-15 起主路径是 Windows 服务 postgresql-x64-16，
# Automatic 开机自启；本脚本只在服务缺失/被删时用，见 docs/wiki/01-windows-env-pitfalls.md §9）。
# 为什么当年不用 Windows 服务：本机终端非管理员，pg_ctl register 报 could not open service manager；
# 为什么用常驻后台 job 包住：pg_ctl start 派生的 postgres 进程挂在调用终端的进程树下，
# 终端 job 结束会被整树回收（实测 23:50 postmaster.pid 丢失→立即关闭），所以本脚本启动后
# Wait-Process 阻塞守住进程树，job 活着 = 数据库活着。
# 日志放 F:\devtools\pg-dev.log：安装目录对当前用户仅读+执行，写日志会 Access is denied（wiki/01）。
# 注意：跑本脚本前先确认 5432 没被服务占着（Get-NetTCPConnection -LocalPort 5432），双主人会 bind 失败。
$ErrorActionPreference = 'Stop'
$pg = 'F:\devtools\PostgreSQL\16\bin\pg_ctl.exe'
& $pg start -D 'F:\devtools\PostgreSQL\16\data' -l 'F:\devtools\pg-dev.log' -w
# 守住进程树：postgres 退出前本脚本不返回（后台 job 常驻）
Wait-Process -Name postgres -ErrorAction SilentlyContinue