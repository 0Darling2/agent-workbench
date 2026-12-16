# JD 对照表（阶段 7 / G7："每个 JD 指得到模块"）

> 六份目标岗位 JD（m00023–m00037 截图）与本仓库模块的映射。
> 面试用法：被问到某项能力时，直接指到文件 + 给出验收数字（见 `docs/guide/G7-一页数字表.md`）。

| JD | 岗位关键词 | 指得到的模块（路径） | 证据数字 |
|----|-----------|---------------------|---------|
| 01/04 映派 | Java + AI 辅助编程 | `platform/`（Boot 3.5.16 全套：web/engine/business/gate/registry/billing/eval/deliverable 8 包 23 类）；AI 协作证据=全仓 commit 历史 + `docs/wiki/` 11 篇 + `AGENTS.md` 公约 | Java 侧 G3 审批 13/13、G4 熔断表 |
| 通付盾 | 论文复现 + Agent 调研 + Dify/LangGraph | RRF 融合=`engine/app/rag/retrieve.py`（原论文 k=60）；**消融实验**=`scripts/ablation_rrf_vs_dense.py`（RRF vs 纯 dense，冻结集 18 题）；LangGraph 深度=四 graph 工厂 `agent_factory.py` + 中间件栈 9 件 | 消融 delta=0（30 篇小语料如实记录，附规模化预期）；after=0.9617 |
| 03 | 语音 + RAG + 评测 + Python | RAG 全链=`engine/app/rag/`（chunking/embeddings/store/retrieve/ingest 五件套）；评测体系=`eval/`（冻结集 183 题 v2.3 + 程序判分 scorer + 线上同路 runner）；Python=engine 全部 | hit@5=1.0、faithfulness=0.925、判分单测 30 用例 |
| FunPlus | Agent/Skills + ClaudeCode 风格 | skills 渐进披露=`engine/app/middleware/skills.py` + `engine/skills/` 三包（description 常驻、正文按需 read_skill）；task 子代理=`subagents/`（ClaudeCode 同款派发纪律：自包含 description/依赖串行/报告截断） | G5 15/15；子代理真派发取证（主对话仅 4 条消息） |
| 06 | 对外交付 + 类 Dify 平台 + 工具注册中心 + LLM 网关 | 注册中心=`platform/registry/` + `RegistryService`（MCP 工具热启停，engine 工具面同步）+ Vue admin `/admin/`；LLM 网关=模型链 fallback `engine/app/middleware/model_resilience.py` + **计费** `platform/billing/`（单价表+微元账+单任务成本）；对外交付=`deliverable/` L2 审批发布+HMAC 下载令牌 | G6 6/6；primary_down 时 fallback qwen-flash 成功率 1.00 |
| 阿里健康 28 届 | Multi-Agent 生产级 + 编排内核 | 四 preset 多智能体=`presets.py`/`agent_factory.py`（同步子代理×2 + 异步深研 graph + 拉模式回传）；生产级=双侧容错（Resilience4j 熔断/舱壁 + 模型 fallback/工具重试白名单）、决策台账 L0/L1/L2、并发双花修复（compare-and-set） | G4 10/10、G5 15/15、绕审批 0 突破 |

## 可选配件（路线 md:97，未做，如实标注）

- 通付盾加餐：HyDE/Self-RAG/CRAG 任选复现——**未做**（现有消融只覆盖 RRF vs dense）。
- 03 加餐：DashScope ASR/TTS demo——**未做**。
- 06 加餐：YAML 工作流配置深化——**已做基础版**（`engine/app/custom_presets.py`：base 继承/白名单校验/坏文件跳过，ops_lite 示例）。

## 一句话叙事（每份 JD 的开场白）

> "我自建了一个企业运营调研与交付工作台：Java Spring Boot 平台层（注册/审批/计费/交付）+ Python LangGraph 引擎层（四 preset 多智能体），
> 两层走 MCP streamable HTTP 和带契约版本的双向 REST。全程评测驱动：183 题冻结评测集，程序判分，
> 从基线 0.11 做到 0.96，每个阶段有门禁数字和 wiki。"
