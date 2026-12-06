-- V7 · 常驻规则记忆表（阶段5 / G5 断言2、3）
-- ⚠ 目标库 = **opsintel_engine**（不是 platform！数据归属红线：engine 库=checkpoint+记忆）
--   执行：psql -U postgres -h 127.0.0.1 -d opsintel_engine -f infra/migrations/V7__agent_rules_engine.sql
-- 为什么落 PG 而不是 LangGraph Store（用户裁决 m04629 选 B）：
--   公开 dev 服务器是 inmem runtime，checkpoint/threads 刷盘到 .langgraph_api 可恢复，
--   但 Store 纯内存不刷盘 → 重启后记忆丢失（实测 SDK 查 Store 返回 None）。
-- 主键 (user_id, preset)：跨用户不串 + 跨 preset 不串（audit 读不到 opsintel 的规则）。
-- 一个 (user,preset) 一行存整份规则文本（单层记忆，不做多条目语义召回）；上限 1500 字符由应用层按行截断。
CREATE TABLE IF NOT EXISTS agent_rules (
    user_id    TEXT        NOT NULL,
    preset     TEXT        NOT NULL,
    content    TEXT        NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, preset)
);

COMMENT ON TABLE agent_rules IS '常驻规则记忆（engine 自有库）：跨会话跨重启生效，按 (user,preset) 隔离';
