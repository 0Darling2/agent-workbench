# G1 门禁验收脚本·下半（阶段 1）：断言 3 = 重启恢复。
# 用法：先跑 g1-check.ps1 → 重启 engine → 再跑本脚本。
# 断言 3：engine 重启后，经 platform 拉 /api/threads/{id}/history 仍含重启前的对话
#   （用户问句 SKU-001 + 工具查出的真值 331，阶段 7 修订：桩 marker 已随 E4 退役），
#   证明 checkpoint 真持久化
#   （dev 形态落 engine/.langgraph_api/*.pckl 快照；PG 落库属部署形态，
#   已由 scripts/pg_checkpoint_demo.py 独立演示，用户裁决 m00876）。
$ErrorActionPreference = 'Stop'
$base = 'http://127.0.0.1:8080'
$root = Split-Path $PSScriptRoot -Parent
$threadFile = Join-Path $root 'var\g1-thread.txt'
if (-not (Test-Path $threadFile)) { throw '先跑 scripts/g1-check.ps1 生成 var/g1-thread.txt' }
$threadId = (Get-Content $threadFile -Raw).Trim()

# 经 platform 代理拉历史（架构红线：engine 不对外，验收脚本也走正门）
$resp = Invoke-WebRequest -Uri "$base/api/threads/$threadId/history" -TimeoutSec 60 -UseBasicParsing
$text = $resp.Content
if ($resp.StatusCode -ne 200) { throw "断言3失败：history HTTP $($resp.StatusCode)" }
if ($text -notmatch 'SKU-001') { throw '断言3失败：重启后历史里没有重启前的用户问句，恢复失败' }
if ($text -notmatch '331') { throw '断言3失败：重启后历史里没有工具查出的真值 331，恢复不完整' }
Write-Host "断言3 PASS：engine 重启后会话 $threadId 完整恢复（问句+工具回复都在）"
Write-Host 'G1 PASS ✔'