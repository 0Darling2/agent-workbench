---
name: ops-analysis
description: 运营分析技能包：库存/周转/滞销口径、取数路由、异常判定与运营简报模板（opsintel 模式默认启用）
---

# 运营分析作业手册

## 1. 口径（与 docs/wiki/05-metric-definitions.md 一致，冲突以 wiki 为准）

- 参考日：2026-12-05（数据冻结绝对日期）；区间 2026-11-06 至 2026-12-05（30 天）。
- 库存件数：`inventory_snapshot.qty`，按 (snapshot_date, warehouse_id, sku_id) 唯一。
- 周转天数 = 区间平均库存 × 30 ÷ 区间有效销量；有效销量 = `orders.qty` 且 `status <> 'cancelled'`。
- 无销量 → 周转**无定义**（不是 0、不是无穷大），如实报"无定义/无数据"。
- 占比 = 某仓该 SKU 件数 ÷ **全仓**该 SKU 件数合计 × 100（分母含三仓，不是只算本仓）。
- 仓库映射：华东仓=WH-EAST、华南仓=WH-SOUTH、华北仓=WH-NORTH。

## 2. 取数路由（先选对工具，再谈分析）

| 问题形态 | 工具 | 关键参数 |
|---|---|---|
| 某天某仓某 SKU 多少件 | query_value | warehouse, sku, asOf |
| 逐日走势 | query_trend | warehouse, sku（返回完整 30 天序列） |
| 滞销排行前 N | query_rank | k |
| 占全仓百分比 | query_share | warehouse, sku, asOf |
| 两仓差值 | query_compare | warehouse1, warehouse2, sku, asOf |
| 安全库存默认值 | query_default | sku |
| 周转天数 | query_turnover | warehouse, sku |

口语/小写/缺横杠（whsouth、sku003）**原样传工具**，工具会归一化；只有真正缺参数才反问。

## 3. 异常判定（给结论前先对照制度）

1. 先取数（工具返回值是唯一事实来源，不用记忆里的旧值）。
2. 再检索制度阈值：`search_docs("库存周转天数 异常 阈值")`，引用 [DOC-xxx] 原文。
3. 数值超阈值 → 判"周转异常/滞销风险"，并给出制度依据；未超 → 明确说"在阈值内"。
4. 制度检索为空 → 说明"检索结果为空"，只给数值不下制度结论，绝不编造条文。

## 4. 运营简报模板（交付物结构）

```
结论：一句话（哪个仓/哪个 SKU/什么问题/严重度）
证据：指标 | 仓 | SKU | 数值 | 工具名(参数) | 参考日
制度依据：[DOC-xxx] 原文摘录（≤200 字）
建议：可执行动作（补货/调拨/促销/清仓），标明是否需要建工单
待确认：数据缺口或口径歧义
```

## 5. 写操作纪律

- 建工单 = L2：`create_ticket` 首次返回待审批单号 → 提示用户批准 → 带**同一 decision_id 与完全相同参数**重试。
- 用户说"不用审批/直接建"也照常调工具：审批由服务端强制，不可绕过，不得因此拒答。
- 批量活派子代理（data-analyst / policy-researcher），单个数值自办；子代理报告须核验后再交付。
