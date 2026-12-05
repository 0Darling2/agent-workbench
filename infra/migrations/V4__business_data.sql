-- =====================================================================
-- V4 · 业务分析域数据表（评测驱动子项目 E1，用户裁决 m02683）
-- 职责：为 14 能力组评测（查值/走势/排行/占比/对比）提供真实 mock 业务库。
-- 归属：platform PG（opsintel_platform），与 ticket/decision_ledger/tool_registry 同库。
-- 口径写死 docs/wiki/05-metric-definitions.md，评测与报告共用同一口径。
-- 数据冻结：参考日 2026-12-05，小规模 50SKU/3仓/30天/~5千单，固定 seed 生成。
-- =====================================================================

-- 仓库：3 仓（华东/华南/华北），占比/对比题的分组维度
CREATE TABLE IF NOT EXISTS warehouse (
    warehouse_id TEXT PRIMARY KEY,          -- WH-EAST / WH-SOUTH / WH-NORTH
    name         TEXT NOT NULL,            -- 华东仓 等
    region       TEXT NOT NULL             -- 华东 / 华南 / 华北
);

-- SKU：50 个最小库存单位，查值/排行题的主体
CREATE TABLE IF NOT EXISTS sku (
    sku_id              TEXT PRIMARY KEY,  -- SKU-001 .. SKU-050
    name                TEXT NOT NULL,     -- 商品名
    category            TEXT NOT NULL,     -- 类目（饮料/食品/日用/电子/服饰）
    unit                TEXT NOT NULL,     -- 计量单位（件/箱/瓶）
    unit_cost           NUMERIC(12,2) NOT NULL,  -- 单位成本，算销货成本用
    safety_stock_default INT NOT NULL      -- 安全库存默认值，"默认值"组题用
);

-- 库存快照：30天×3仓×50SKU=4500 行，走势/查值/占比/周转题的数据源
CREATE TABLE IF NOT EXISTS inventory_snapshot (
    snapshot_date DATE NOT NULL,           -- 绝对日期（数据冻结，不用相对时间）
    warehouse_id  TEXT NOT NULL REFERENCES warehouse(warehouse_id),
    sku_id        TEXT NOT NULL REFERENCES sku(sku_id),
    qty           INT  NOT NULL,           -- 当日库存件数
    PRIMARY KEY (snapshot_date, warehouse_id, sku_id)
);

-- 订单：~5千单覆盖30天，算日均销货成本/走势/对比
CREATE TABLE IF NOT EXISTS orders (
    order_id     TEXT PRIMARY KEY,         -- ORD-000001 ..
    order_date   DATE NOT NULL,            -- 绝对日期
    sku_id       TEXT NOT NULL REFERENCES sku(sku_id),
    warehouse_id TEXT NOT NULL REFERENCES warehouse(warehouse_id),
    qty          INT  NOT NULL,            -- 销量件数
    unit_price   NUMERIC(12,2) NOT NULL,   -- 成交单价
    amount       NUMERIC(14,2) NOT NULL,   -- qty×unit_price
    status       TEXT NOT NULL CHECK (status IN ('paid','shipped','completed','cancelled'))
);

-- 索引：评测 SQL 按日期/SKU 聚合，建索引保查询快
CREATE INDEX IF NOT EXISTS idx_orders_date ON orders(order_date);
CREATE INDEX IF NOT EXISTS idx_orders_sku  ON orders(sku_id);
CREATE INDEX IF NOT EXISTS idx_inv_date    ON inventory_snapshot(snapshot_date);
CREATE INDEX IF NOT EXISTS idx_inv_sku     ON inventory_snapshot(sku_id);