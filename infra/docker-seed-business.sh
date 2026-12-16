#!/bin/bash
# 容器库首启第三步（03-，排在 01 建库、02 迁移之后）：灌冻结业务数据。
# 为什么用仓库里的 CSV 而不是重跑生成器：data/business/*.csv 是 E1 冻结产物
#   （seed=20261205，sha256 见 freeze.json），评测集标准答案锚定这份快照——
#   CSV 入库（git 追踪），任何人 clone 后 compose 首启即得到与 dev 库逐字节一致的业务数据。
# \copy 走 psql 客户端侧读文件（容器内路径 /business 由 compose 只读挂载）。
set -euo pipefail

for t in warehouse sku inventory_snapshot orders; do
  echo "[seed] opsintel_platform.$t <- /business/$t.csv"
  psql -v ON_ERROR_STOP=1 -U postgres -d opsintel_platform \
    -c "\copy $t FROM '/business/$t.csv' WITH (FORMAT CSV, HEADER true)"
done

echo "[seed] business data done"
