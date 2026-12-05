-- 评测子项目 E3：evalstore 兼容 v2 评测（程序判分 / 线上同路 / 14 能力组 + 三通道）。
-- 为什么加 detail 而非另建表：append-only 证据表统一存放各代评测，run 级 metrics 已用 jsonb 容纳任意汇总；
--   用例级 v2 结构（group/channel/action/passed/score/reason/extracted）与 G2（kind/hit/faithfulness）不同，
--   用一个 detail jsonb 存整条用例 payload，既保留 G2 旧行，又让 v2 富结构可复盘（before/after 对比的数据源）。
-- 为什么放开 kind/hit/retrieved_doc_ids 的 NOT NULL：v2 用例没有这些 G2 专有字段（改由 detail 承载），
--   强制非空会让 v2 落库 500（E3 首跑实测根因）。G2 旧行仍带这些值，不受影响。
ALTER TABLE eval_case_result ADD COLUMN IF NOT EXISTS detail JSONB;
ALTER TABLE eval_case_result ALTER COLUMN kind DROP NOT NULL;
ALTER TABLE eval_case_result ALTER COLUMN hit DROP NOT NULL;
ALTER TABLE eval_case_result ALTER COLUMN retrieved_doc_ids DROP NOT NULL;
