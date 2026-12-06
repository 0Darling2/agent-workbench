# G5 断言2 的"重启后记忆仍在"段：重启 engine 之后跑本脚本。
# 为什么单独一段：记忆存 LangGraph Store（dev 落 .langgraph_api，重启可恢复），
#   要证明"跨会话 + 跨进程重启"都活着，必须在重启后再读一次（与 G1 recovery 同款两段式）。
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$env:PYTHONUTF8 = '1'
$env:NO_PROXY = '127.0.0.1,localhost'
$env:no_proxy = '127.0.0.1,localhost'
Get-Content "$root\engine\.env" -Encoding UTF8 | ForEach-Object {
    if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$') {
        [Environment]::SetEnvironmentVariable($matches[1], $matches[2], 'Process')
    }
}
Push-Location $root
uv run --project engine python scripts/g5_flow.py memory
$code = $LASTEXITCODE
Pop-Location
"G5_MEMORY_EXIT=$code"
exit $code
