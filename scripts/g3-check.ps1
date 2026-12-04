# G3 验收一条命令（阶段 3）。职责：预灌 engine/.env（模型 key + PLATFORM 地址）后跑 scripts/g3_flow.py。
# 为什么预灌 .env：g3_flow 在主进程外独立跑，导入 app.tools 需要 OPENAI_*/PLATFORM_* 环境变量；与 run-eval.ps1 同手法。
# 三组断言（审批建单 / 绕审批必败 / 注册中心启停同步）全过 → exit 0 → 打印 G3 PASS。
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
Get-Content "$root\engine\.env" | ForEach-Object {
    if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$') {
        [Environment]::SetEnvironmentVariable($matches[1], $matches[2], 'Process')
    }
}
$env:PYTHONUTF8 = '1'
Push-Location $root
uv run --project engine python scripts/g3_flow.py
$code = $LASTEXITCODE
Pop-Location
if ($code -ne 0) { throw "G3 未通过 (exit $code)" }
'G3 PASS'