-- V8：阶段 7 计费表（用户裁决 m07906：可观测 = 计费表 + 一页数字表；路线 md:94 "gateway 计费表=单任务 Token 成本"）。
-- 目标库：opsintel_platform（数据归属红线：计费属平台侧业务数据）。
--
-- 为什么用"微元"(micros, 1元=1e6微元) 的 BIGINT 而不是 DECIMAL/浮点：
--   计费要对账，全整数运算无舍入歧义；展示层再除 1e6 转元。
-- 为什么单价单独一张表而不是写死在 Java：
--   模型价格是运营数据不是代码逻辑，改价不改码、即时生效（BillingService 每次现查，小表无缓存一致性问题）。

-- 单价表（微元/百万 token）。种子价格=百炼/DeepSeek 官网 2025-12 挂牌价，演示用途；商用前按合同价改这里。
CREATE TABLE IF NOT EXISTS billing_model_price (
    model                TEXT PRIMARY KEY,
    input_micros_per_1m  BIGINT NOT NULL,          -- 输入价：微元/百万token
    output_micros_per_1m BIGINT NOT NULL,          -- 输出价：微元/百万token
    note                 TEXT,                     -- 价格来源备注
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT now()
);
INSERT INTO billing_model_price (model, input_micros_per_1m, output_micros_per_1m, note) VALUES
    ('qwen-plus',     800000, 2000000, '百炼挂牌价 输入¥0.8/输出¥2 每百万token'),
    ('qwen-flash',    150000, 1500000, '百炼挂牌价 输入¥0.15/输出¥1.5 每百万token'),
    ('qwen-max',      2400000, 9600000, '百炼挂牌价 输入¥2.4/输出¥9.6 每百万token'),
    ('deepseek-chat', 200000, 800000, 'DeepSeek 挂牌价 输入¥0.2/输出¥0.8 每百万token（跨平台末跳备用）')
ON CONFLICT (model) DO NOTHING;

-- 用量流水：engine 计费中间件每次模型调用上报一行（append-only，与 eval_case_result 同哲学：只增不改，可审计）。
CREATE TABLE IF NOT EXISTS billing_usage (
    id            BIGSERIAL PRIMARY KEY,
    thread_id     TEXT NOT NULL,                   -- 会话id：子代理/异步任务透传父 thread_id，"单任务成本"按此聚合
    preset        TEXT NOT NULL,                   -- 哪个 agent 预设花的钱（opsintel/research/audit/deep_research）
    model         TEXT NOT NULL,                   -- 实际应答模型（fallback 发生时记录的是兜底档，不是主档）
    input_tokens  INT NOT NULL DEFAULT 0,
    output_tokens INT NOT NULL DEFAULT 0,
    cost_micros   BIGINT NOT NULL DEFAULT 0,       -- 入库时按当时单价算好留痕（改价不回溯历史账单）
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_billing_usage_thread  ON billing_usage (thread_id);
CREATE INDEX IF NOT EXISTS idx_billing_usage_created ON billing_usage (created_at DESC);

COMMENT ON TABLE billing_usage IS '每次模型调用一行，engine billing 中间件上报；cost_micros 按 billing_model_price 当时单价计算留痕';
COMMENT ON TABLE billing_model_price IS '模型单价（微元/百万token）；改价即时生效，不回溯历史流水';
