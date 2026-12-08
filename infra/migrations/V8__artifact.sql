-- V8 · 阶段 6 / G6：交付物元数据（platform 库 opsintel_platform）
-- 为什么元数据在 platform 而文件在本地目录：数据归属红线——业务/注册/评测/计费/交付物台账归 platform；
--   engine 只负责"生成"，生成完立刻上传，自己不持有产物台账（沙箱临时目录跑完即删）。
-- 一次报告 = 一个 report_group + 两行（xlsx / pdf）：发布按组批准，一次人工批准放行整组，
--   避免"Excel 批了 PDF 没批"这种半发布状态。

CREATE TABLE IF NOT EXISTS artifact (
    artifact_id   UUID PRIMARY KEY,
    report_group  UUID NOT NULL,                 -- 同一次报告的两个文件共享
    title         TEXT NOT NULL,
    kind          TEXT NOT NULL CHECK (kind IN ('xlsx', 'pdf')),
    storage_path  TEXT NOT NULL,                 -- 落盘绝对/相对路径（本机目录，用户裁决：本地存储）
    bytes         BIGINT NOT NULL,
    sha256        TEXT NOT NULL,                 -- 服务端自算，不信客户端上报
    status        TEXT NOT NULL CHECK (status IN ('verified', 'published', 'rejected')),
    thread_id     TEXT,                          -- 来源会话，便于审计"谁让生成的"
    created_by    TEXT NOT NULL,                 -- 身份三元组里的 user（系统注入，非模型自报）
    decision_id   UUID,                          -- 发布批准单号（L2）
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    published_at  TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_artifact_group ON artifact (report_group);
CREATE INDEX IF NOT EXISTS idx_artifact_status ON artifact (status);

COMMENT ON TABLE artifact IS '交付物台账：过校验(verified)→经批准发布(published)；未发布不可下载';