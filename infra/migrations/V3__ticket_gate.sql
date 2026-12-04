-- V3 阶段3 / G3：工单业务域 + 决策台账（审批通行证）+ 工具注册中心。
-- 数据归属红线：三表全落 platform 库（业务/审批/注册归 Java 侧），engine 不碰。
-- 幂等：IF NOT EXISTS + ON CONFLICT，重复执行不炸（与 V2 同哲学）。

-- ① 工单表：阶段3 唯一业务域（用户裁决 m02211：只做工单，不做库存真表）。
--    状态机 open→assigned→closed 用 CHECK 约束钉死，非法状态直接写库失败（数据库兜底，不靠应用自觉）。
CREATE TABLE IF NOT EXISTS ticket (
    id           BIGSERIAL PRIMARY KEY,
    ticket_no    TEXT NOT NULL UNIQUE,                 -- 人类可读单号 TK-<日期>-<序号>，对外引用用它不用自增 id
    title        TEXT NOT NULL,
    description  TEXT NOT NULL DEFAULT '',
    priority     TEXT NOT NULL DEFAULT 'normal'
                 CHECK (priority IN ('low','normal','high','urgent')),
    status       TEXT NOT NULL DEFAULT 'open'
                 CHECK (status IN ('open','assigned','closed')),
    requester    TEXT NOT NULL,                        -- 发起人工号（隔离三元组的 user 腿，阶段3 由调用方声明）
    assignee     TEXT,                                 -- 指派给谁；open 阶段可空
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ② 决策台账：Decision Gate 的落地。每条 L2 写操作请求一行，审批通过后签发 HMAC 一次性通行证。
--    为什么 token 存库：审批与签发是同一事务的两步，存下来便于 GET /token 取回 + 审计回放；
--    一次性靠 used_at 标记（用过即废），防重放靠 args_digest 绑定（改参数即失效）。
CREATE TABLE IF NOT EXISTS decision_ledger (
    id               BIGSERIAL PRIMARY KEY,
    decision_id      UUID NOT NULL UNIQUE,             -- 对外引用的审批单号（nonce 角色：全局唯一）
    level            TEXT NOT NULL CHECK (level IN ('L0','L1','L2')),
    tool_name        TEXT NOT NULL,                    -- 申请调用的工具名（token 绑定它，防挪用到别的工具）
    args_digest      TEXT NOT NULL,                    -- 规范化参数的 SHA-256（token 绑定它，防参数篡改）
    payload          JSONB NOT NULL,                   -- 完整参数快照，供人工审批时审阅
    requested_by     TEXT NOT NULL,
    status           TEXT NOT NULL DEFAULT 'pending'
                     CHECK (status IN ('pending','approved','rejected','used','expired')),
    decided_by       TEXT,                             -- 审批人工号
    decided_at       TIMESTAMPTZ,
    token            TEXT,                             -- 审批通过时签发的 HMAC 通行证（base64url payload.sig）
    token_expires_at TIMESTAMPTZ,                      -- 通行证过期时刻（默认签发后 10 分钟）
    used_at          TIMESTAMPTZ,                      -- 通行证核销时刻（一次性：非空即拒二次使用）
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_decision_status ON decision_ledger(status);

-- ③ 工具注册中心：MCP 工具面的元数据 + 启停开关。registry 停用 → platform 从 MCP server 摘除该工具
--    → 推送 engine reload → engine 工具面同步消失（G3 断言3）。
CREATE TABLE IF NOT EXISTS tool_registry (
    id             BIGSERIAL PRIMARY KEY,
    tool_name      TEXT NOT NULL UNIQUE,
    version        TEXT NOT NULL DEFAULT '1.0.0',
    description    TEXT NOT NULL DEFAULT '',
    required_level TEXT NOT NULL DEFAULT 'L0'          -- L0=读（自动）/ L2=写（需审批通行证）
                   CHECK (required_level IN ('L0','L1','L2')),
    enabled        BOOLEAN NOT NULL DEFAULT TRUE,
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 注册三个工单工具（幂等 upsert）。create_ticket 是 L2 写操作，读工具 L0。
INSERT INTO tool_registry(tool_name, version, description, required_level, enabled) VALUES
    ('create_ticket', '1.0.0', '创建工单（L2 写操作，需审批通行证）', 'L2', TRUE),
    ('get_ticket',    '1.0.0', '按单号查询工单详情',                'L0', TRUE),
    ('list_tickets',  '1.0.0', '按状态列出工单',                    'L0', TRUE)
ON CONFLICT (tool_name) DO NOTHING;