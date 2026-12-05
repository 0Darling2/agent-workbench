-- =====================================================================
-- V6 · 业务取数工具注册种子（评测驱动子项目 E4，用户裁决：语义专工具）
-- 职责：把 BusinessTools 的七个 @Tool 登记进 tool_registry，全 L0 只读、默认启用。
-- 归属：platform PG（opsintel_platform），与 V3 工单三工具同表。
-- 为什么 L0：取数不改业务状态，无写操作 → 无需 Decision Gate 审批（与 create_ticket 的 L2 对照）。
-- 为什么登记：RegistryService 按本表启停工具；未登记的工具 toggle 会报"工具未注册"。
-- 幂等：ON CONFLICT DO NOTHING，重复执行不覆盖人工启停状态。
-- =====================================================================

INSERT INTO tool_registry (tool_name, version, description, required_level, enabled)
VALUES
    ('query_value',    '1.0.0', '查值：某仓某SKU某绝对日期库存件数',        'L0', TRUE),
    ('query_trend',    '1.0.0', '走势：某仓某SKU冻结区间逐日库存序列',      'L0', TRUE),
    ('query_rank',     '1.0.0', '排行：周转最慢top-k（有销量，降序）',      'L0', TRUE),
    ('query_share',    '1.0.0', '占比：某仓某SKU占该SKU全仓库存百分比',     'L0', TRUE),
    ('query_compare',  '1.0.0', '对比：两仓同SKU同日期库存差值',            'L0', TRUE),
    ('query_default',  '1.0.0', '默认值：某SKU安全库存默认件数',            'L0', TRUE),
    ('query_turnover', '1.0.0', '周转：某仓某SKU周转天数（无销量→无定义）', 'L0', TRUE)
ON CONFLICT (tool_name) DO NOTHING;