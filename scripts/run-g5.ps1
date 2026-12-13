# G5 验收（阶段5）：四断言全走线上同路（platform /api/chat → engine 真实 agent）。
# 前置：PG/platform(:8080)/engine(:2024) 都在跑；engine 建议用 run-engine-g5.ps1 起（演示档阈值，断言4 才易触发）。
# 断言：1 异步不卡前台 2 跨会话记忆 3 preset 切换+记忆不串+模型档位 4 offload/摘要可解释 5 replan 审批链端到端（m07906 批办补）。
# 重启后记忆仍在：重启 engine 后跑 scripts/run-g5-memory.ps1（与 G1 的 check/recovery 两段式同款）。
# 参数：-Part all（默认全量，断言4 需演示档）| memory | replan（只跑断言5，可用默认档，m07906 批办新增）。
param([string]$Part = 'all')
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
# 预检：两个服务都得活着，否则断言会假失败
$pf = Invoke-WebRequest -Uri 'http://127.0.0.1:8080/actuator/health' -UseBasicParsing -TimeoutSec 15
$eg = Invoke-WebRequest -Uri 'http://127.0.0.1:2024/ok' -UseBasicParsing -TimeoutSec 15
"platform: $($pf.Content)  engine: $($eg.Content)"
Push-Location $root
uv run --project engine python scripts/g5_flow.py $Part
$code = $LASTEXITCODE
Pop-Location
"G5_EXIT=$code"
exit $code
