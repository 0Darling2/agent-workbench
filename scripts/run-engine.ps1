# 启动 Python Agent 引擎（阶段 1 / G1）。
# 版本钉死 langgraph-api==0.12.5 / langgraph-cli[inmem]==0.4.31（=教材仓库uv.lock 同版，教材对齐）。
# checkpoint 形态（用户裁决 m00876，详见 wiki/01 第 5 节）：公开 dev 全版本固定 inmem runtime，
# 快照落 engine/.langgraph_api/*.pckl（重启可恢复）；PG 落库属部署形态（阶段 7）。
# G1 断言 3 = 重启恢复：g1-check.ps1 → 重启本脚本 → g1-recovery.ps1。
# 为什么先手动加载 .env：确保模型配置/POSTGRES_URI 在进程环境里（不依赖 cli 的加载时机）。
# 为什么 PYTHONUTF8=1：中文 Windows 默认 GBK，langgraph.json 里的中文注释会解码炸（见 wiki/01）。
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
# -Encoding UTF8：.env 含中文注释/占位，PS5.1 默认按 GBK 读会 mangling（曾致 DeepSeek 占位误判已填）。
Get-Content "$root\engine\.env" -Encoding UTF8 | ForEach-Object {
    if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$') {
        [Environment]::SetEnvironmentVariable($matches[1], $matches[2], 'Process')
    }
}
$env:PYTHONUTF8 = '1'
# NO_PROXY：阶段5 异步深研要自调用本机 engine（http://127.0.0.1:2024）。
# 本机系统代理是 127.0.0.1:7897，httpx 默认 trust_env 会把 localhost 请求也送进代理→连不上自己。
# 显式排除本机地址，保证"后台 run 由同一 dev 服务器承载"这条自调用链走得通（外网模型请求仍走代理）。
$env:NO_PROXY = '127.0.0.1,localhost'
$env:no_proxy = '127.0.0.1,localhost'
Push-Location "$root\engine"
# --no-reload（cli.py:442 有此开关）：inmem 每 10s 刷盘 .langgraph_api/*.pckl 会被 watchfiles
# 误判为代码变更→每 10s 重载一次，请求打在重载间隙的旧代码上（阶段2 首跑 500 的真根因）。
# 关掉自动重载后改代码需手动重启本脚本，换来评测/对话期间进程稳定。
uv run langgraph dev --n-jobs-per-worker 5 --no-browser --no-reload --port 2024
Pop-Location