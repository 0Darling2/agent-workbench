#!/bin/bash
# 容器库首次初始化时按版本号顺序重放迁移（docker-entrypoint-initdb.d 按文件名排序，
# 本脚本以 02- 前缀排在 01-init-db.sql 建库之后；仅当 pgdata 卷为空时执行一次）。
# 为什么不用 Flyway：dev 形态迁移历来手工重放，且存在两个 V8 同号文件
#   （V8__artifact.sql 与 V8__billing.sql），Flyway 会直接拒绝；部署形态沿用同一份
#   SQL 与同一个顺序，保证容器库与 dev 库结构一致，不引入第二套迁移事实。
# 为什么显式列文件而不是 for *.sql：字母序会把 V10 排在 V2 前面（V10__ < V2__），必须人工钉死顺序。
# 数据归属红线：V7（agent_rules 记忆表）属 engine 库，其余属 platform 库，互不串门。
set -euo pipefail

for f in \
  V2__evalstore.sql \
  V3__ticket_gate.sql \
  V4__business_data.sql \
  V5__eval_v2.sql \
  V6__business_tools_registry.sql \
  V8__artifact.sql \
  V8__billing.sql \
  V9__app_user.sql \
  V10__app_user_disabled.sql
do
  echo "[migrate] opsintel_platform <- $f"
  psql -v ON_ERROR_STOP=1 -U postgres -d opsintel_platform -f "/migrations/$f"
done

echo "[migrate] opsintel_engine <- V7__agent_rules_engine.sql"
psql -v ON_ERROR_STOP=1 -U postgres -d opsintel_engine -f /migrations/V7__agent_rules_engine.sql

echo "[migrate] done"
