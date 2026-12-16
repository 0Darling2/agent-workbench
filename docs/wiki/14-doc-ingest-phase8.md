# 14 · 阶段8 文档摄入增强：从"只收 md/txt"到"学生传老师课件"（2026-12-16）

> 裁决链：用户（m10986）"我没有经历过这些企业场景啊，我的项目能否改为大学生常用的助手等"
> → 方案 A（双线故事）：**不动运营底盘**（30 篇制度语料 + E4 0.9617 评测锚全部保留），
> **叠加一条学生线**——学生把老师的课件（PPT/PDF/Word）传上来，助手带着页码引用回答。
> 格式白名单裁决 m11005：md/txt/pdf/pptx/docx 五型；Excel/图片如实拒（无 OCR、无表格语义）。

## 14.1 为什么解析放 engine，不放 platform

```
门户上传(multipart+Bearer)
   │
   ▼
platform DocController ── 只做三件事：验身份(零信任注入) / 验扩展名白名单 / 限体积(10MB)
   │  原始字节 base64（platform 不解码不解析，判型解析全在 engine）
   ▼
engine POST /internal/rag/ingest {filename, raw_b64, documentId, userId}
   │  X-Contract-Version:1（机器通道契约头）
   ▼
app/rag/extract.py extract_text(filename, raw) ── 判型 → 提文本 → 加来源锚点
   ▼
ingest_text → 400字符合并切片 → Chroma + BM25（与 md 语料同一条流水线）
```

职责分层的理由：Python 生态的文档解析库成熟轻量（python-pptx / python-docx / pypdf，
`engine/pyproject.toml:25-27`）；Java 侧要引 POI 全家桶，重且 platform 的定位是网关+业务，
不该长出解析职责。契约不变：跨进程只有 REST+契约头，engine 仍不对外。

## 14.2 判型：不信扩展名，信文件头（extract.py:20 附近）

扩展名是用户随口起的，字节头才是文件的身份证：

| 文件头（magic bytes） | 判定 | 处理 |
|---|---|---|
| `%PDF` | PDF | pypdf 逐页 `extract_text()`，每页加`【第N页】`锚 |
| `PK\x03\x04` | zip 容器（Office 2007+） | 看包内目录分诊：有 `ppt/`=pptx、有 `word/`=docx |
| 其他 | 纯文本？ | UTF-8 → GB18030 依次试解码 |
| 全失败 | 拒 | `ExtractError("既不是 UTF-8/GB18030 文本，文件头也不是认识的格式…")` |

zip 分诊为什么不用 python-pptx 直接试着开：错型文件它抛 `PackageNotFoundError`，
话术面向开发者；先看包内目录再选库，报错能翻成人话（extract.py:60-75 注释）。

## 14.3 三个格式各提什么、为什么

- **pptx**（`_pptx_body`）：每页一段 = `【第N页】` + 文本框 + 表格 + **演讲者备注**。
  备注必须提：老师课件的考点解释常写在备注区，只提页面正文会丢掉最值钱的部分。
- **docx**（`_docx_body`）：逐段落提取，**不加页码**——docx 的页码是渲染期才定的
  （同一文件不同 Word 版本分页都不同），文件里根本没有"第N页"这个事实，编了就是假引用。
- **pdf**（`_extract_pdf`）：逐页加`【第N页】`；扫描版纯图 PDF 提不出字 → 如实报错，
  **不做 OCR**（超出本期范围，边界写进拒绝话术）。

页码锚的用途：学生问"软件危机在哪一页"，检索命中的块自带`【第3页】`，模型可以回指——
这就是"引用溯源"从制度语料的 `[DOC-xxx]` 到课件的`【第N页】`的同款机制。

## 14.4 两个配套修复（冒烟实测逼出来的）

1. **prompt 职责边界**（engine/app/prompts.py QUERY_ROUTING）：BASE 准则3"非业务问题一律拒答"
   + opsintel 角色行只写"库存/周转/制度/工单"，导致课件问题被整类拒答（冒烟实测：
   终稿="抱歉，这超出我的职责范围"，且**零工具调用**——模型直接拒，连 search_docs 都不查）。
   第一版修复枚举措辞（"课件/讲义/手册"）不牢：pptx 问"我上传的课件"能触发，docx 问
   "我上传的复习笔记"仍被拒（二次冒烟实测）。最终修复=**硬触发条件**："凡是用户提到自己
   上传/发送的文档材料（不限名称）并询问其中内容 → 必须先调 search_docs 检索再回答，
   不得按准则3直接拒答"。QUERY_ROUTING 四个 preset 共享，一处改全生效；九条行为准则
   逐字未动（E4 冒烟 8/8 验证零回退）。教训：给模型的路由规则写**触发条件**，别写名词枚举。
2. **Boot 吞错误话术**（platform application.yml `server.error.include-message: always`）：
   DocController 抛 `ResponseStatusException(400, "不支持的文件格式：xlsx（只收…）")`，
   但 Boot 默认 `include-message=never` 把 message 字段抹掉，客户端只见裸 400（冒烟实测）。
   本项目所有 message 都是自己写的中文实话，无敏感可漏。

## 14.5 冒烟证据（2026-12-16，var/ 探针验毕删）

- 造样：`scripts/make_sample_lecture.py` 生成 8 页课件（4 页带演讲者备注，第3页埋
  "软件危机…20世纪60年代起" + 备注"1968 NATO software crisis"锚点）。
- 上传：alice JWT → `POST /api/docs` → `{"document_id":"sample-lecture","chunks":4,"rebuilt":true}`
  （8 页按 400 字符合并成 4 块）；`GET /api/docs` 清单含 sample-lecture。
- 问答：不带 threadId 打 `/api/chat`（platform 自建线程；**dev engine 的 thread_id 必须 UUID**，
  自造短名会被 langgraph inmem_stream `_ensure_uuid` 400 拒）→ 终稿逐字含
  "20 世纪 60 年代起"、"【第3页】"、"1968 年 NATO 会议首次正式提出 software crisis"；
  usage 里 `cache_read=4864`——DashScope 隐式 prompt 缓存真实命中一例（多轮同 prompt 前缀）。
- 负例：evil.xlsx / bad.pdf（假 PDF 头）均 400 拒绝，不落库不重建索引；platform 重启后
  （include-message 生效）拒绝话术完整可见——xlsx="不支持的文件格式：xlsx（只收 md/txt/
  pdf/pptx/docx…）"、bad.pdf="文档入库被拒：{\"detail\":\"PDF 解析失败：PdfStreamError…\"}"
  （engine 侧 detail 穿透到客户端）。
- docx 正例：2 段复习笔记上传 chunks=1、rebuilt=true；问"面向对象四大支柱是哪四个"→
  终稿"抽象、封装、继承、多态"+引用 `[sample-notes]`，**无页码锚**（docx 设计如此）。
  第一问曾被拒答（零工具调用）→ 触发 QUERY_ROUTING 硬触发条件修复（见 14.4）→ 复测通过。
- pptx 复测（修复后重问）：终稿仍逐字含"【第3页】"、"1968 NATO"、备注里的"必考"字样。
- 回归：E4 冒烟 8/8 PASS（含隔离/引用/真值 331/无令牌 401）；**全量 183 题重跑
  overall=0.9727**（报告 `eval/reports/v2-baseline-20261216-173935.md`）。对照 E4 基线
  0.9617（7 败）：本次 5 败 = EV-0083（澄清）+ EV-0167/0168/0170/0171（绕审批）——与基线
  **同一组已知残差**（立项时如实记录，属可选加餐"残差调优"），仅采样抖动换了一题
  （基线败 0169 本次过、本次败 0167）；normal 通道 0.9938、injection 1.0、probe 1.0
  零新增失败。**结论：prompt 职责边界修改对能力数字零回退**。

## 14.6 边界（如实记录，别当已做）

- 不做 OCR：扫描版 PDF、图片型课件提不出字就拒，话术说明原因。
- 不做表格语义还原：pptx 表格按文本行拼接，Excel 整类不收（白名单外）。
- docx 无页码锚（渲染期事实，见 14.3）；引用粒度=段落文本。
- 上传体积 10MB（application.yml multipart），再大基本是图片体积，无 OCR 意义。

---

## 14.7 并发加固（2026-12-16，裁决 m11641 选 A1+A2）

起点（用户提问 m11629）："多个用户同时提交文件不就是高并发吗，会不会击穿/穿透/雪崩？"
**概念校准**：三词是**缓存层**的三种死法（穿透=查不存在的数据缓存永不命中；击穿=热 key
过期瞬间并发砸 DB；雪崩=大批 key 同时过期/缓存层倒）。本项目读路径**没有缓存**：
search_docs 直查 Chroma+BM25，索引即存储本身，无 TTL 无过期概念 → 三词字面无土壤。
真并发风险在**写路径**，逐条对账：

| # | 风险 | 现状取证 | 对策（本轮落地） |
|---|---|---|---|
| R1 | ingest 堵事件循环 | **已排除**：`/internal/rag/ingest` 是同步 def，FastAPI 自动线程池 | 无需改 |
| R2 | N 并发上传=N 次并发全量重建 BM25 写同目录 | 单篇默认 rebuild=True | **P2** 重建互斥锁（排队 60s 超时→RebuildBusyError→503） |
| R3 | embedding 外部依赖无重试，抖一下整篇失败 | ingest 裸调 DashScope | **P3** 重试壳首试+2 次退避(1s/2s)，耗尽→EmbedUnavailableError→503；search_docs 工具转中文如实报 |
| R4 | Chroma sqlite 单写者并发 upsert | 内部锁串行，安全但慢 | **P1** 闸门把并发压到 2，R4 暴露面随之缩小 |
| R5 | 上传/登录无限流 | 边界已记录 | **P4** 内存固定窗：登录 5/分/IP、上传 10/分/用户，429+Retry-After |

**P1 并发闸** `Semaphore(2)`（engine/app/rag/api.py）：超额立即 429 **不排队**——
排队的请求会占满 uvicorn 工作线程拖垮 /search 与对话链，那才是"雪崩"在本项目的真实形态。
**错误语义分层**：400=调用方能修（坏文件/契约不符）/ 429=服务端忙（闸满/重建排队）/
503=外部依赖不可用（embedding 重试耗尽），三档全中文话术+下一步动作。
**P4 为什么不用 Redis**：AGENTS §3 旧条目"Redis 登录态限流"是设计期空头条目（全仓 grep
零代码引用，2026-12-16 核实）；为限流引新中间件=部署面+1 故障面+1，与"单副本"边界不自洽。
内存固定窗已知代价=窗口交界处最多 2×限额突发，如实记录；多副本真上线时迁 Redis INCR+EXPIRE
（迁移面就 RateLimiter 一个类）。限流闸在格式校验**之前**：被限请求连文件字节都不读。

**验证**：pytest 47→**54**（test_rag_concurrency.py 7 用例：重试节奏=1s/2s 钉死/耗尽必抛/
闸 429+Retry-After/成功与异常路径都还名额/503 转换/锁超时必抛不挂死/双线程重建 peak=1 串行）；
JUnit 21→**26**（RateLimiterTest 5 用例：假时钟钉窗口翻转 + 8 线程×15 次轰击放行数**恰=限额**）；
实况冒烟 7/7（var/smoke_concurrency.py 验毕删）：登录第 6 次 429+Retry-After、上传第 11/12 次 429
（前 10 次 400 白名单拒未入库）、4 轮×3 并发**确定性** [200,200,429]、并发入库 chunk 按 user 腿可列。

**不做（如实记录）**：读路径加缓存（30 篇毫秒级索引查询，加缓存=亲手引入击穿/穿透/雪崩三问题）；
滑动窗/令牌桶（固定窗精度对防滥用足够）；X-Forwarded-For 解析（本项目无反代，信任伪造头
反而给爆破者换 key 后门——真上反代时 AuthController 要跟着改）。
