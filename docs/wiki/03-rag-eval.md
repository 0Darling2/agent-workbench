# 03 阶段 2：RAG 双索引 + 评测闭环（G2）

## 链路总览

```
上传:  浏览器/脚本 → platform POST /api/docs(multipart) → engine POST /internal/rag/ingest
       → 解析 md → 切片(400字/重叠60) → DashScope text-embedding-v3(1024维)
       → Chroma upsert(Dense腿) + bm25s/jieba 全量重建(BM25腿)
检索:  engine POST /internal/rag/search（隔离三元组 user+thread+document_id）
       → Dense top20(Chroma where) + BM25 top20(全量打分后过滤授权集合)
       → RRF(k=60) 融合 → gte-rerank-v2 重排 top5（故障降级回 RRF 序，留 reranked=false 痕）
评测:  eval/run_eval.py → 60 用例 → hit@5 / faithfulness(qwen-plus judge) / 越权通过率
       → POST platform /api/eval/runs（契约② X-Contract-Version:1）→ evalstore 两表 append-only
```

## 关键决策与理由（面试 tradeoff 素材）

1. **向量库=Chroma 嵌入式**（用户裁决 m00993）。Milvus 要 Docker（本机无）、milvus-lite 不支持 Windows、
   pgvector Windows 需 VS C++ 工具链编译（官方 README 无现成包）。Chroma pip 直装、metadata where
   天然映射隔离三元组。叙事：dev 嵌入式 / 部署 Milvus，与 checkpoint 形态裁决（m00876）同构。
2. **RRF 而非加权融合**：两腿分数量纲不同（余弦 0~1 vs BM25 无上界），加权要调参且跨语料不稳；
   RRF 只用排名，免调参、单腿异常鲁棒。k=60=原论文默认。
3. **BM25 全局建索引、检索后过滤**：bm25s 无元数据概念；30 文档全量打分毫秒级，正确性不受影响；
   规模上来换分区索引——先正确后性能的顺序自觉。
4. **重排可降级**：gte-rerank 走 DashScope 原生 API，故障退回 RRF 序并留痕；检索可用性优先于精度。
5. **切片 400 字/重叠 60**：制度文档以句群为语义单位，硬切会把阈值数字与判定条件切散；
   重叠保边界句。当前语料每篇 1 块（正文<400 字），重叠机制在长文档阶段才真正受力。
6. **judge 用 LLM 且理由落库**：字符串匹配误杀同义改写；judge_reason 原文进 eval_case_result，
   人工抽查 AI 判分有证据链（AI 协作证据进 repo 的约定）。
7. **评测写入方是 Python、存储查询出口是 Java**：judge/检索在 Python 生态，Java 只做存储出口——
   生态分工红线又一例；evalstore append-only 保"改进前后两张表"可对比。

## 隔离三元组的三个强制点

- ingest：元数据写死 user_id/thread_id/document_id（调用方声明，阶段 3 换认证注入）。
- dense 腿：Chroma query where 双条件 + 结果再过滤 allowed 集合（双保险防 where 拼错静默漏权）。
- bm25 腿：打分后只保留 allowed_chunk_ids；越权身份 allowed 为空 → 两腿皆空 → hits=[]。
- 评测 20 条越权用例（10 跨 user + 10 跨 thread）把"返回空"定义为 pass，漏权即红。

## 评测集设计（ground truth 同源）

`scripts/gen_stage2_data.py` 一个生成器同时产出 30 篇语料与 60 条 QA：文档里的数字与
expect_fact 出自同一算术 → 改语料=改评测，永不失配。问句把数字挖空（"超过23天"→"超过多少天"）
防答案泄漏进问题。normal 40 条验 hit@5+faithfulness；cross 20 条验隔离。

## G2 验收与复跑

1. 常驻三服务（run-postgres / run-engine / run-platform）。
2. `uv run --project engine python scripts/gen_stage2_data.py`（语料+评测集，确定性可复算）。
3. `uv run --project engine python scripts/ingest_corpus.py`（经 platform 上传口灌 30 篇）。
4. `scripts/run-eval.ps1`（一条命令出基线表，报告落 eval/reports/）。
5. `scripts/g2-check.ps1`：断言1 基线表存在含 hit@5；断言2 越权 20 条全空；断言3 platform 库可查 run+60 用例。

## 本阶段踩坑（已修）

- langgraph-api 0.12.5 只带 starlette 不带 fastapi：自定义 http app 需 `uv add fastapi` 显式依赖。
- PG 驱动 runtime scope 时编译期不能 import org.postgresql.util.PGobject：jsonb 改 SQL 侧 `?::jsonb`
  cast + 字符串参数，编译零耦合（比 PGobject 更干净）。
- Chroma/bm25 本地产物进 .gitignore（engine/.chroma、engine/.bm25），可由 ingest 脚本复算。
- bm25s `get_scores` 只收**扁平 token 列表**、返回一维分数向量（源码 `bm25s/__init__.py:622-635`）；
  多写 `[0]` 取成标量 → `IndexError: invalid index to scalar variable`（首跑 500 根因之一）。
- **评测问句必须带细则 scope**：同类目 6 篇语义几乎相同，不带编号=一题六解，作答枚举全部阈值、
  judge 对单一事实必判矛盾（首跑 faithfulness=0.075 的真根因，不是检索问题）。
  修：问句前缀正文原字面 scope（`SCOPE_TPL`）+ 作答 prompt 约束"只答点名编号那篇、给唯一数值"。
- **judge 要校准**：作答常给裸数字（"20"），旧 prompt 让 judge 语义挑刺（"20 等于 20 天并未超过"→误判 0）。
  修：prompt 明确"裸数字单位/语义以标准事实为准，只比数值与条件，不做额外推理"→ faithfulness 0.8625→0.925。
- **读侧 jsonb 也要解包**：`queryForList` 返回驱动 PGobject，Jackson 序列化成
  `{"type":"jsonb","value":"...","null":false}` 漏给前端（G2 断言2 取不到 cross_pass 的根因）。
  修：SELECT `::text` + Jackson 解析回 Map/List，与写侧同哲学（编译零驱动耦合）。
- PS 5.1 `Invoke-WebRequest` 对无 charset 的 JSON 响应按 latin1 解码 → 中文显示乱码；
  **库内编码其实正常**（psql UTF8 验证）。排查编码问题先直连库看，别信终端显示。

## 基线演进（面试资产：改进前后两张表）

| run | hit@5 | faithfulness | 改动 |
|---|---|---|---|
| 20261204-005340 | 0.85 | 0.075 | 首跑：问句无 scope + judge 未校准 |
| 20261204-005632 | 1.0 | 0.8625 | 问句带 scope + 作答约束单篇 |
| 20261204-005847 | 1.0 | 0.925 | judge 校准裸数字语义 |

剩余 0.075 缺口=3 条 0.5/0 用例，留阶段 3+ 检索/作答改进时复跑对比（append-only 表的意义）。