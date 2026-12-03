# 启动 Python Agent 引擎（阶段 1 / G1）。
# 版本钉死 langgraph-api==0.12.5 / langgraph-cli[inmem]==0.4.31（=教材仓库uv.lock 同版，教材对齐）。
# checkpoint 形态（用户裁决 m00876，详见 wiki/01 第 5 节）：公开 dev 全版本固定 inmem runtime，
# 快照落 engine/.langgraph_api/*.pckl（重启可恢复）；PG 落库属部署形态（阶段 7）。
# G1 断言 3 = 重启恢复：g1-check.ps1 → 重启本脚本 → g1-recovery.ps1。
# 为什么先手动加载 .env：确保模型配置/POSTGRES_URI 在进程环境里（不依赖 cli 的加载时机）。
# 为什么 PYTHONUTF8=1：中文 Windows 默认 GBK，langgraph.json 里的中文注释会解码炸（见 wiki/01）。
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
Get-Content "$root\engine\.env" | ForEach-Object {
    if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$') {
        [Environment]::SetEnvironmentVariable($matches[1], $matches[2], 'Process')
    }
}
$env:PYTHONUTF8 = '1'
Push-Location "$root\engine"
uv run langgraph dev --n-jobs-per-worker 5 --no-browser --port 2024
Pop-Location