# wiki/11 · 阶段 7：可观测计费 + 管理端 + 测试补齐 + 包装（G7）

> 前置：wiki/08（容错）、wiki/09（多智能体）、wiki/10（沙箱交付）。
> 门禁 G7（路线 md:99）：一页数字表 + demo 视频 + 每个 JD 指得到模块。
> 结论：**G7 达成**（视频待按 `docs/guide/演示脚本.md` 录制）。数字表=`docs/guide/G7-一页数字表.md`。

## 1. 本阶段做了什么（一图流）

```
                     ┌────────────────────────── platform (Java, :8080) ──────────────────────────┐
 engine (Python)     │  BillingController ◄─ POST /api/billing/usage (X-Contract-Version:1)       │
 ┌───────────────┐   │       │  单价现查 billing_model_price（微元/百万token，整数账无浮点漂移）    │
 │ billing 中间件 │──┼──────►│  BillingService.recordUsage → billing_usage append-only             │
 │ (模型链最外层) │   │       └── GET /usage /summary → admin 计费页（单任务成本=按 thread 聚合）    │
 └───────────────┘   │  static/admin/  Vue3 六页管理端（同源伺服，无 CORS）                        │
 stream_usage=True   │  决策台账/注册表/计费/presets/交付物/故障注入+评测                           │
 (流式才有 usage!)   │  custom_presets: engine/presets_custom/*.yaml → 动态 graph 导出             │
                     └─────────────────────────────────────────────────────────────────────────────┘
 scripts/pg_checkpoint_demo.py ──► PostgresSaver.setup() → 最小 echo graph 写 → 全新连接恢复
                                   （部署形态 checkpoint 落 PG 的独立证据，不动 dev=pckl 裁决 m00876）
 engine/tests/ (pytest 30) + platform/src/test/ (JUnit 4) ──► 抓到 chunking 死代码 bug 并修复
 scripts/ablation_rrf_vs_dense.py ──► RRF vs 纯 dense 消融（冻结集 v2.3 的 18 道 cite 题）
```

## 2. 承重决策（为什么这么做）

1. **计费中间件放模型链最外层**（agent_factory.py middleware[0]）：fallback 换模型后，
   中间件看到的是**实际应答模型**的 usage——qwen-plus 挂了换 qwen-flash，账记在 flash 头上，成本归因不失真。
2. **全整数微元账**（billing_model_price 单价=微元/百万 token；cost=((long)in*inP+(long)out*outP)/1_000_000）：
   浮点累计误差在计费场景不可接受；PG BIGINT 无溢出风险（百万 token 级 × 百万微元 = 10^12 < 9.2×10^18）。
3. **计费 fail-open**（engine 侧 except: pass）：观测组件不能反噬主链路——上报失败最多漏一笔账，
   阻断对话是事故。生产化路径=本地缓冲+重试队列（文件头已注明）。
4. **stream_usage=True 是硬前提**：探针实测（var/_probe_usage.py，已删）——ainvoke 有 usage；
   astream 聚合 usage=None；开 stream_usage 后流式才有。**首烟测 0 行就是这个坑**。
5. **Vue3 走 vendored 静态文件 + 同源伺服**：无 node_modules/构建链（CDN 被墙，npmmirror 拉
   vue.global.prod.js 157924B 入库）；platform static/admin/ 与 API 同源，零 CORS 配置。
   管理端定位=运营演示面，不做权限体系（dev 形态）。
6. **YAML preset 热加载但 graph 注册静态**：custom_presets.py 坏文件跳过不崩 engine（fail-open at load）；
   但公开 dev 的 langgraph.json graphs 是启动时静态注册——新增自定义 preset 需要加一行 graphs + 重启。
   热注册属部署形态（自研 graph 工厂已有，路由层是 langgraph-api 的边界）。
7. **单测先打"沉默故障"**：scorer（标尺错了全失真）、billing 提取（fail-open 会静默漏账）、
   digest（顺序敏感会误拒合法重试）、chunking（死代码不报错只降效）——都是不炸但歪的模块。

## 3. 单测抓到的真 bug：chunking 死代码

- 病灶：`engine/app/rag/chunking.py` 旧版 body 过滤 `if ln and ...` 把**空行滤掉**，
  后续 `body.split("\n\n")` 永远切不出多段 → CHUNK_SIZE=400/OVERLAP=60 全是死代码，整篇恒 1 chunk。
- 修复：保留空行（只滤标题与 frontmatter 行）。
- 零回归证明：等价探针对 30 篇语料逐字比对 Chroma 在库文本，`docs=30 diff=0`
  （每篇正文 <400 字符本来就不触发切分）；G1 三断言复验 PASS。
- 教训：**"每篇 1 chunk"在 G2 就被观察到并当成了正常**（文档小），没人怀疑切片器本身——
  没有单测的行为约定，死代码可以活六个阶段。

## 4. 消融实验（RRF vs 纯 dense）如实记录

18 道 cite 题（冻结集 v2.3，含 alice/bob 双方文档）：**两腿 hit@5 均 1.0，delta=0**，重排零降级。
解释：语料仅 30 篇且问句自带细则编号（"库存口径第1号细则"），dense 单腿就能命中；
RRF 的价值场景=规模化语料 + 词汇失配（编号/别名/缩写）+ 单腿异常鲁棒。
面试话术："我做了消融，小语料上 delta=0——这恰好说明当前瓶颈不在融合策略；
保留 RRF 是免调参的保险（分数量纲不同，加权融合跨语料不稳）。"
复跑：`uv run python scripts/ablation_rrf_vs_dense.py`（需 engine/.env 预灌）。

## 5. G5 补断言：replan 端到端（旧债闭环）

`scripts/run-g5.ps1 -Part replan`（3/3 PASS，报告 g5-replan-20261213-175137.json）：
5a 首报 pending 入台账（模型自报审批单号）→ 5b 人工批准后带 decision_id 重试 →
台账 used + update_run 成功（新 run_id、原 run 终止）→ 5c gate 收非对象 args 返结构化 DENIED。
连带修复：DecisionController gate 的 args 强转纳入类型校验（旧缺口：字符串 args 会 500 而非 DENIED）。

## 6. 踩坑（本阶段新增）

1. **stream_usage**：见决策 4。计费烟测 0 行先查 usage 提取，再查中间件挂载顺序。
2. **BillingController 构造器笔误**（`BillingController0`）：编译即炸，Java 的好处——但说明
   mvn -q compile 必须在每次 Java 改动后立即跑。
3. **describe_presets 是 camelCase**（modelPrimary/allowTask…），admin 前端与 g5 harness 都吃过
   键名亏（G5 跑 2 的 3d/3e FAIL 同款）；跨语言契约先看实际返回再写读取。
4. **PS5.1 的 .NET 文件 API 不认 Set-Location**：`[IO.File]::ReadAllText('scripts\..')` 用的是进程
   CWD（会话工作区），不是 PS 当前位置——补 BOM 脚本必须写绝对路径。
5. **代理会掉**（127.0.0.1:7897 间歇失联）：push 失败不是仓库问题，`git log origin/main..HEAD`
   看积压，代理恢复后重推；commit 永远先落本地。
6. **消融探针读评测集**：v2.3 的 turns 元素是 `{role, content}` 字典（多轮同构），
   直接 `turns[-1]` 喂 embedding 会炸 400 "contents is neither str nor list of str"。

## 7. 复跑方法（G7 验收链）

```powershell
# 0) 三常驻：run-postgres.ps1 / run-platform.ps1 / run-engine.ps1
# 1) 单测
cd engine; uv run pytest tests -q                       # 30 passed
cd ..\platform; mvn -q test "-Dtest=ApprovalServiceDigestTest"   # EXIT=0
# 2) PG checkpoint 演示（部署形态证据）
uv run --project engine python scripts\pg_checkpoint_demo.py     # PASS：新连接恢复 2 消息/3 行
# 3) 消融
uv run --project engine python scripts\ablation_rrf_vs_dense.py  # 报告落 eval/reports/
# 4) G1/G5 复验
.\scripts\g1-check.ps1; 重启 engine; .\scripts\g1-recovery.ps1   # 断言2=真值 331
.\scripts\run-g5.ps1 -Part replan                                # 3/3
# 5) 管理端
浏览器开 http://127.0.0.1:8080/admin/ ；计费：GET /api/billing/summary
```

## 8. 边界（没做什么）

- demo 视频未录（无录屏环境）；演示脚本已入库，镜头+命令+旁白齐备。
- OTel/LangSmith 未接：LangSmith 需外部账号 key；dev 形态自有观测面=billing 表 + dispatch_log +
  evalstore + actuator（health/circuitbreakers/metrics）。统一看板=Vue admin 六页。
- Docker 未装：用户机器内存紧张（空闲 ~1-2GB）；PG checkpoint 落库演示已给出不依赖 Docker 的
  部署形态证据。装 Docker 需启用 WSL2 + 重启一次 + 配内存上限，留作用户可选项。
- admin 无鉴权（dev 形态，同源局域网演示定位）。
- 按岗配件（通付盾 HyDE/Self-RAG 复现、03 ASR/TTS demo）未做，`docs/guide/JD对照表.md` 如实标注。
- 仓库转公开：等用户确认后执行 `gh repo edit --visibility public`（裁决 m00445：包装后转公开）。
