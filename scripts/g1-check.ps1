# G1 门禁验收脚本（阶段 1）：三条断言全过才算 G1 通过。
# 用法：powershell -File scripts/g1-check.ps1   （前提：PG/Redis/engine/platform 都已起）
# 断言 1：SSE 流式对话能走完（platform 代理 engine 不断流）。
# 断言 2：工具真的被调到（回复里带桩 marker [G1-STUB]，证明不是模型编的）。
# 断言 3：checkpoint 落 Postgres（engine 库 checkpoints 表行数 > 0）。
$ErrorActionPreference = 'Stop'
$base = 'http://127.0.0.1:8080'

# --- 断言 1+2：发一条会触发工具的提问，收完整 SSE 流 ---
$body = '{"message":"SKU-001 的库存和周转天数是多少？"}'
$resp = Invoke-WebRequest -Uri "$base/api/chat" -Method Post -Body $body -ContentType 'application/json' -TimeoutSec 180
$text = $resp.Content
if ($resp.StatusCode -ne 200) { throw "断言1失败：HTTP $($resp.StatusCode)" }
Write-Host "断言1 PASS：SSE 流完整返回（$($text.Length) 字符）"
if ($text -notmatch 'G1-STUB') { throw '断言2失败：回复不含工具桩 marker，工具可能没被调用' }
Write-Host '断言2 PASS：工具调用闭环（含 [G1-STUB] marker）'

# --- 断言 3：checkpoint 表有行 ---
$env:PGPASSWORD = 'opsintel'
$psql = 'F:\devtools\PostgreSQL\16\bin\psql.exe'   # 用户裁决：PG 装 F 盘（C 盘空间紧张）
$count = & $psql -U postgres -h 127.0.0.1 -d opsintel_engine -t -A -c 'SELECT count(*) FROM checkpoints;'
if ([int]$count -le 0) { throw '断言3失败：checkpoints 表为空，checkpoint 没落库' }
Write-Host "断言3 PASS：checkpoints 行数 = $count"
Write-Host 'G1 PASS ✔'
