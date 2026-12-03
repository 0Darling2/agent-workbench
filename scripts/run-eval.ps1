# 评测一条命令（阶段 2 / G2）。职责：预灌 engine/.env（模型 key）后跑 eval/run_eval.py。
# 为什么预灌 .env：runner 在主进程外独立跑，不经过 langgraph 的 env 加载；与 run-engine.ps1 同手法。
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
Get-Content "$root\engine\.env" | ForEach-Object {
    if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$') {
        [Environment]::SetEnvironmentVariable($matches[1], $matches[2], 'Process')
    }
}
$env:PYTHONUTF8 = '1'
Push-Location $root
uv run --project engine python eval/run_eval.py
Pop-Location