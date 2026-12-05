# 评测集 v2 一条命令（评测子项目 E3）。职责：预灌 engine/.env 后跑 eval/run_eval_v2.py（线上同路 + 程序判分）。
# 为什么预灌 .env：runner 独立进程跑，不经 langgraph env 加载；与 run-eval.ps1 同手法。
# 为什么走 /api/chat：线上同路（用户三原则），测端到端真实行为，不走检索捷径。
param([string]$Label = "baseline")   # before/after 标签，透传给 runner 区分两张对比表
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
Get-Content "$root\engine\.env" | ForEach-Object {
    if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$') {
        [Environment]::SetEnvironmentVariable($matches[1], $matches[2], 'Process')
    }
}
$env:PYTHONUTF8 = '1'
Push-Location $root
uv run --project engine python eval/run_eval_v2.py $Label
Pop-Location
