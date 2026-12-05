# G4 故障注入验收 launcher（阶段 4）。预灌 engine/.env（模型 key/MCP 地址）+ UTF8，跑 g4_fault_injection.py。
# 需双服务已起（阶段4代码：platform Resilience4j + engine model_resilience）。
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
Get-Content "$root\engine\.env" -Encoding UTF8 | ForEach-Object {
    if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$') {
        [Environment]::SetEnvironmentVariable($matches[1], $matches[2], 'Process')
    }
}
$env:PYTHONUTF8 = '1'
Set-Location $root
uv run --project "$root\engine" python "$root\scripts\g4_fault_injection.py"