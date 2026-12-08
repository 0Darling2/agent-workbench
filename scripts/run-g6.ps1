# G6 验收 launcher（阶段6 · 沙箱交付）。预灌 engine/.env 后跑端到端断言。
# 为什么预灌：断言5 会 import engine 工具层，需要 PLATFORM_BASE_URL 等环境变量。
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)
Get-Content engine/.env -Encoding UTF8 | ForEach-Object {
    if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$') {
        [Environment]::SetEnvironmentVariable($matches[1], $matches[2])
    }
}
$env:PYTHONUTF8 = '1'
$env:NO_PROXY = '127.0.0.1,localhost'
$env:no_proxy = '127.0.0.1,localhost'
& uv run --project engine python scripts/g6_flow.py
"G6_EXIT=$LASTEXITCODE"
exit $LASTEXITCODE