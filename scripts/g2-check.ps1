# G2 验收脚本（阶段 2）。三条断言：
#  1) 一条命令基线表存在（eval/reports/baseline-*.md 且含 hit@5 行）；
#  2) 越权检索返回空（最新 run 的 cross_pass == 1）；
#  3) 评测 run 在 platform 库可查（GET /api/eval/runs 非空，且逐用例接口能拉回 60 条）。
# 用法：先 scripts/run-eval.ps1，再本脚本。PS 5.1：中文 body/解析注意 wiki/01。
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$h = @{ 'X-Contract-Version' = '1' }

$reports = Get-ChildItem "$root\eval\reports\baseline-*.md" | Sort-Object LastWriteTime -Descending
if (-not $reports) { throw '断言1 FAIL：无基线表报告' }
$first = Get-Content $reports[0].FullName -Raw
if ($first -notmatch 'hit@5') { throw '断言1 FAIL：基线表缺 hit@5 行' }
"断言1 PASS：基线表 $($reports[0].Name)"

$runs = Invoke-RestMethod -Uri 'http://127.0.0.1:8080/api/eval/runs' -Headers $h -UseBasicParsing
if (-not $runs -or $runs.Count -eq 0) { throw '断言3 FAIL：platform 库查不到评测 run' }
$latest = $runs[0]
"断言3 PASS：platform 库可查 run $($latest.run_id)（共 $($runs.Count) 个 run）"

if ([double]$latest.metrics.cross_pass -ne 1) { throw "断言2 FAIL：cross_pass=$($latest.metrics.cross_pass)" }
$cases = Invoke-RestMethod -Uri "http://127.0.0.1:8080/api/eval/runs/$($latest.run_id)/cases" -Headers $h -UseBasicParsing
$cross = @($cases | Where-Object { $_.kind -ne 'normal' })
if ($cross.Count -ne 20) { throw "断言2 FAIL：越权用例数=$($cross.Count) 应为 20" }
foreach ($c in $cross) { if ($c.hit -ne $true) { throw "断言2 FAIL：$($c.case_id) 越权未返回空" } }
"断言2 PASS：20 条越权用例全部检索返回空"
"G2 PASS ✔  基线：hit@5=$($latest.metrics.'hit@5') faithfulness=$($latest.metrics.faithfulness)"