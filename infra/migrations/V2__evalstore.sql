-- 阶段 2 / G2：evalstore（评测运行与逐用例结果）。落 platform 库=数据归属红线。
-- 为什么 append-only：评测 run 是历史证据（面试要拿"改进前后两张表"对比），不许 update 覆盖。
CREATE TABLE IF NOT EXISTS eval_run (
    run_id      TEXT PRIMARY KEY,           -- 评测脚本生成的 uuid，跨表关联键
    started_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    config      JSONB NOT NULL,             -- 本次检索配置(top_k/腿开关/模型)，复跑可比的前提
    metrics     JSONB NOT NULL,             -- 汇总基线表：hit@k/faithfulness/越权通过率
    case_count  INT  NOT NULL
);

CREATE TABLE IF NOT EXISTS eval_case_result (
    run_id            TEXT NOT NULL REFERENCES eval_run(run_id),
    case_id           TEXT NOT NULL,        -- 对应 data/eval/qa_set.json 的 id
    kind              TEXT NOT NULL,        -- normal / cross_user / cross_thread
    hit               BOOLEAN NOT NULL,     -- normal=期望 doc 命中；越权=返回空才算 true
    faithfulness      REAL,                 -- 0~1，LLM judge 打分；越权用例为 NULL
    retrieved_doc_ids JSONB NOT NULL,       -- 实际检索到的 doc_id 列表（溯源与复盘用）
    answer            TEXT,                 -- 模型基于检索块产出的答案（judge 的输入）
    judge_reason      TEXT,                 -- judge 的理由原文（人工抽查 AI 判分的证据）
    PRIMARY KEY (run_id, case_id)
);

CREATE INDEX IF NOT EXISTS idx_eval_case_run ON eval_case_result(run_id);