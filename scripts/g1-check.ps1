# G1 门禁验收脚本·上半（阶段 1；阶段 7 修订：断言 2 从桩 marker 改为真实业务值）。
# 用法：powershell -File scripts/g1-check.ps1   （前提：PG/Redis/engine/platform 都已起）
# 断言 1：SSE 流式对话能走完（platform 代理 engine 不断流）。
# 断言 2：工具真的被调到——E4 起 lookup_inventory 桩已退役，改断言 query_value 查 V4 冻结库
#   的真值（华东仓 SKU-001 2026-12-05 库存=331 件），并确认旧桩 marker 不再出现。
# 断言 3 在哪：scripts/g1-recovery.ps1 —— 用户裁决 m00876：公开 dev 服务器 checkpoint 只落
#   本地 pickle 快照（engine/.langgraph_api/），PG 落库属部署形态（已由 scripts/pg_checkpoint_demo.py 单独演示），
#   故断言 3 = 重启 engine 后旧对话仍可恢复（真持久化），由本脚本写 var/g1-thread.txt 衔接。
$ErrorActionPreference = 'Stop'
$base = 'http://127.0.0.1:8080'

# --- JWT 上线（2026-12）：/api/chat 在认证拦截名单，先真登录拿 Bearer 令牌 ---
# 演示账号 = infra/migrations/V9__app_user.sql 种子（仅本地 dev）；/api/auth 不在拦截名单无需令牌。
# g1-recovery.ps1 只读 /api/threads/{id}/history（本期不在名单），无需改造。
$loginBody = '{"username":"alice","password":"alice123"}'
$login = Invoke-RestMethod -Uri "$base/api/auth/login" -Method Post -Body $loginBody -ContentType 'application/json' -TimeoutSec 30
$authHeader = @{ Authorization = "Bearer $($login.token)" }

# --- 断言 1+2：发一条会触发工具的提问，收完整 SSE 流 ---
# 问句带仓名：避免 agent 走澄清分支（评测集口径，缺参会反问而不是查库）
$body = '{"message":"华东仓 SKU-001 现在库存多少件？"}'
# PS 5.1 非交互模式必须 -UseBasicParsing；中文 body 显式转 UTF-8 字节，避免按 GBK 发出去
$resp = Invoke-WebRequest -Uri "$base/api/chat" -Method Post -Headers $authHeader -Body ([System.Text.Encoding]::UTF8.GetBytes($body)) -ContentType 'application/json; charset=utf-8' -TimeoutSec 180 -UseBasicParsing
$text = $resp.Content
if ($resp.StatusCode -ne 200) { throw "断言1失败：HTTP $($resp.StatusCode)" }
Write-Host "断言1 PASS：SSE 流完整返回（$($text.Length) 字符）"
if ($text -match 'G1-STUB') { throw '断言2失败：回复仍含已退役的桩 marker [G1-STUB]' }
if ($text -notmatch '331') { throw '断言2失败：回复不含 query_value 真值 331，工具可能没被调用' }
Write-Host '断言2 PASS：工具调用闭环（query_value 查冻结库真值 331 件）'

# --- 记会话 id：流首事件 event:thread 由 ChatController 注入 ---
if ($text -notmatch 'event:thread\s*\r?\ndata:([0-9a-fA-F-]+)') { throw '拿不到流首 thread 事件，无法做重启恢复验收' }
$threadId = $matches[1]
$varDir = Join-Path (Split-Path $PSScriptRoot -Parent) 'var'
New-Item -ItemType Directory -Path $varDir -Force | Out-Null
Set-Content -Path (Join-Path $varDir 'g1-thread.txt') -Value $threadId -Encoding UTF8
Write-Host "会话 id 已存 var/g1-thread.txt：$threadId"
Write-Host '上半 PASS ✔  下一步：重启 engine（重跑 scripts/run-engine.ps1），再跑 scripts/g1-recovery.ps1'