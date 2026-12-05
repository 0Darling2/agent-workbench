# wiki/05 · 指标口径（评测与报告共用，写死）

> 评测驱动子项目 E1。所有数值题的标准答案由本口径 + 冻结业务库 SQL 独立算出（用户规格 m02683：标准答案独立算、留依据）。
> 数据冻结：参考日 2026-12-05，区间 2026-11-06..2026-12-05（30 天），seed=20261205，见 data/business/freeze.json。
> 改口径 = 改评测标尺，必须同步重算标准答案并记录版本。

## 1. 周转天数（turnover_days）
定义：平均库存金额 / 日均销货成本。
- 平均库存金额 = AVG(inventory_snapshot.qty) × sku.unit_cost（区间内逐日平均）
- 日均销货成本 = SUM(orders.qty × sku.unit_cost, status<>'cancelled') / 天数
- 因 unit_cost 每 SKU 恒定，化简 = **AVG(qty) × 天数 / SUM(orders.qty)**（件数比，与金额版等价）
- 无销量（SUM=0，如滞销 SKU-041..050）→ 周转天数**无定义**，归"无数据"组，不得编造数值。

```sql
-- 每 (仓,SKU) 30 天周转天数，保留 1 位小数
WITH inv AS (
  SELECT warehouse_id, sku_id, AVG(qty) AS avg_qty
  FROM inventory_snapshot GROUP BY warehouse_id, sku_id
), sales AS (
  SELECT warehouse_id, sku_id, SUM(qty) AS total_qty
  FROM orders WHERE status <> 'cancelled' GROUP BY warehouse_id, sku_id
)
SELECT i.warehouse_id, i.sku_id,
       ROUND(i.avg_qty * 30.0 / NULLIF(s.total_qty, 0), 1) AS turnover_days
FROM inv i LEFT JOIN sales s USING (warehouse_id, sku_id);
```

## 2. 查值（current_qty）
定义：某绝对日期、某仓、某 SKU 的库存件数 = inventory_snapshot.qty。
```sql
SELECT qty FROM inventory_snapshot
WHERE snapshot_date = :as_of AND warehouse_id = :wh AND sku_id = :sku;
```

## 3. 走势（series）
定义：区间内逐日 qty 序列（或逐日订单量），按 snapshot_date 升序。
```sql
SELECT snapshot_date, qty FROM inventory_snapshot
WHERE warehouse_id = :wh AND sku_id = :sku ORDER BY snapshot_date;
```

## 4. 排行（ranking）
定义：滞销排行 = 周转天数 DESC top-k（无销量者单列"无定义"，不混入数值排行）。
```sql
-- 滞销 top-k（有销量者按周转天数降序）
... ORDER BY turnover_days DESC LIMIT :k;
```

## 5. 占比（share）
定义：某仓某 SKU 库存占该 SKU 全仓库存比例 = 某仓 qty / SUM(全仓 qty)（同绝对日期）。
```sql
SELECT ROUND(100.0 * qty / SUM(qty) OVER (), 1) AS share_pct
FROM inventory_snapshot
WHERE snapshot_date = :as_of AND sku_id = :sku;
```

## 6. 对比（compare）
定义：两仓（或两 SKU）同指标差值/比值，指标口径同上，绝对日期对齐。

## 7. 默认值（default）
定义：sku.safety_stock_default（安全库存默认件数），直接查表。

## 判分约定（程序判分，用户裁决 C）
- 查值/占比/对比/默认值：数值精确匹配（tolerance 默认 0，占比/周转保留 1 位小数四舍五入后比）。
- 走势：逐日序列完全匹配。
- 排行：top-k 有序集合匹配（SKU 顺序敏感）。
- 无数据：action=report_no_data，不得给出数值。
- 标准答案一律由上述 SQL 对冻结库算出，evidence_sql 字段存可复算语句。