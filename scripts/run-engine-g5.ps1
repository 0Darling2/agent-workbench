# G5 演示档启动 engine：把 offload/摘要阈值调小，让"触发"在几十条消息内可见（验收断言4）。
# 为什么单独一个启动脚本而不改 .env：.env 是日常运行配置（默认 8000 字符 / 40 条消息，见 presets.py），
#   演示档只在验收时生效，验完用 run-engine.ps1 起回默认档——阈值是配置旋钮，不是硬编码。
# OFFLOAD_CHARS=1200：query_rank(k=50) 的结果约 1500 字符 > 1200 → 必触发转存。
# SUM_MESSAGES=12：连续 8 轮对话（每轮 human+ai+tool≈4 条）→ 必触发自动摘要。
$env:OFFLOAD_CHARS = '1200'
$env:SUM_MESSAGES = '12'
$env:NO_PROXY = '127.0.0.1,localhost'
$env:no_proxy = '127.0.0.1,localhost'
& "$PSScriptRoot\run-engine.ps1"
