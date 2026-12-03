# G1 门禁验收脚本·上半（阶段 1）：断言 1+2，并记下会话 id 供重启恢复验收用。
# 用法：powershell -File scripts/g1-check.ps1   （前提：PG/Redis/engine/platform 都已起）
# 断言 1：SSE 流式对话能走完（platform 代理 engine 不断流）。
# 断言 2：工具真的被调到（回复里带桩 marker [G1-STUB]，证明不是模型编的）。
# 断言 3 在哪：scripts/g1-recovery.ps1 —— 用户裁决 m00876：公开 dev 服务器 checkpoint 只落
#   本地 pickle 快照（engine/.langgraph_api/），PG 落库属部署形态（阶段 7 再验），
#   故断言 3 = 重启 engine 后旧对话仍可恢复（真持久化），由本脚本写 var/g1-thread.txt 衔接。
$ErrorActionPreference = 'Stop'
$base = 'http://127.0.0.1:8080'

# --- 断言 1+2：发一条会触发工具的提问，收完整 SSE 流 ---
$body = '{"message":"SKU-001 的库存和周转天数是多少？"}'
# PS 5.1 非交互模式必须 -UseBasicParsing；中文 body 显式转 UTF-8 字节，避免按 GBK 发出去
$resp = Invoke-WebRequest -Uri "$base/api/chat" -Method Post -Body ([System.Text.Encoding]::UTF8.GetBytes($body)) -ContentType 'application/json; charset=utf-8' -TimeoutSec 180 -UseBasicParsing
$text = $resp.Content
if ($resp.StatusCode -ne 200) { throw "断言1失败：HTTP $($resp.StatusCode)" }
Write-Host "断言1 PASS：SSE 流完整返回（$($text.Length) 字符）"
if ($text -notmatch 'G1-STUB') { throw '断言2失败：回复不含工具桩 marker，工具可能没被调用' }
Write-Host '断言2 PASS：工具调用闭环（含 [G1-STUB] marker）'

# --- 记会话 id：流首事件 event:thread 由 ChatController 注入 ---
if ($text -notmatch 'event:thread\s*\r?\ndata:([0-9a-fA-F-]+)') { throw '拿不到流首 thread 事件，无法做重启恢复验收' }
$threadId = $matches[1]
$varDir = Join-Path (Split-Path $PSScriptRoot -Parent) 'var'
New-Item -ItemType Directory -Path $varDir -Force | Out-Null
Set-Content -Path (Join-Path $varDir 'g1-thread.txt') -Value $threadId -Encoding UTF8
Write-Host "会话 id 已存 var/g1-thread.txt：$threadId"
Write-Host '上半 PASS ✔  下一步：重启 engine（重跑 scripts/run-engine.ps1），再跑 scripts/g1-recovery.ps1'