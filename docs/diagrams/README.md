# 项目图解索引（docs/diagrams）

> 目的：**看图看懂这个项目怎么运转**。每张图对应一个代码文件夹，节点上标了真实文件与行号，
> 打开 HTML 可以点节点看出处；PNG 是同一张图的静态截图，方便快速扫。
>
> 所有图都由 archify 生成，过四道自动门（validate / deliver / check / 真实浏览器 browser-check），
> 并**逐张肉眼复核过截图**（自动门抓不到文字重叠这类问题）。
>
> 每张图都有同名静态截图：把链接里的 `.html` 换成 `.png` 即可（如 [app.png](app.png)）。
> HTML 默认缩放级会隐藏细注解，切到 **FULL** 看全部；关键事实同时写在节点标签与图下方 cards 里。

## 一、推荐阅读顺序

想从零理解项目，按这个顺序看，每一步都建立在前一步上：

| 步 | 图 | 你会明白 |
|---|---|---|
| 1 | [app](app.html) | 一个 agent 是怎么被"装配"出来的：preset 配置 → 挑工具 → 挂中间件 → 四个 graph |
| 2 | [engine-callflow](engine-callflow.html) | 一次提问的完整旅程：用户 → Java → engine → 模型 → 工具 → 回答 |
| 3 | [web](web.html) | Java 侧的门面：聊天 SSE 代理、文档上传、故障开关 |
| 4 | [engine](engine.html) | Java 怎么调 Python（EngineClient 六个方法） |
| 5 | [middleware](middleware.html) | 每次问模型前后的四道关卡：模型容错 / 工具过滤 / 上下文预算 / 技能披露 |
| 6 | [engine-branches](engine-branches.html) | 模型选中工具之后分四条路：取数 / 检索 / 子代理 / 异步 |
| 7 | [mcp](mcp.html) | Python 怎么调 Java 的工具（MCP 与普通 REST 两个地址的区别） |
| 8 | [business](business.html) | Java 业务侧：七个取数工具 + 工单 + 熔断舱壁 |
| 9 | [config](config.html) | Java 的 @Tool 方法怎么变成 MCP 工具挂上去 |
| 10 | [registry](registry.html) | 工具启停怎么从 Java 同步到 Python 的工具面 |
| 11 | [rag](rag.html) | 文档怎么进来、怎么被搜到（入库链 + 检索链） |
| 12 | [memory](memory.html) | 常驻规则怎么存进 PG、怎么注入提示词 |
| 13 | [subagents-callmap](subagents-callmap.html) | 子代理与异步任务：谁调谁、装配与运行两种箭头 |
| 14 | [gate](gate.html) | 审批闸门：登记 → 人批 → 签通行证 → 七道闸验签核销 |
| 15 | [sandbox](sandbox.html) | 数据关进子进程做成 Excel/PDF：限时、洗环境、验文件头 |
| 16 | [deliverables](deliverables.html) | Python 侧交付工具：生成草稿 + 申请发布（两段式 L2） |
| 17 | [deliverable](deliverable.html) | Java 侧产物把关：校验入库 → 发布审批 → 签名下载 |
| 18 | [stage6-code](stage6-code.html) | 阶段6 两层新增代码的全景（生成在 Python，把关在 Java） |
| 19 | [eval](eval.html) | 评测结果怎么入库、怎么查 |
| 20 | [billing-chain](billing-chain.html) | 阶段7 计费：用量怎么变成整数微元账（最外层中间件 → 契约门 → 单价现查 → append-only） |
| 21 | [admin-console](admin-console.html) | 阶段7 管理端：同源伺服六 tab、写操作走人门、错误 fail-loud |
| 22 | [presets-custom](presets-custom.html) | 阶段7 自定义 preset：yaml 白名单校验、坏文件跳过、静态注册要重启 |
| 23 | [checkpoint-forms](checkpoint-forms.html) | 阶段7 checkpoint 两形态：dev 刷盘 pckl vs 部署 PG 落库（数行证据） |

## 二、按侧分类

### engine（Python，:2024）

| 图 | 对应文件夹 | 一句话 |
|---|---|---|
| [app](app.html) | `engine/app/`（根目录文件） | agent 装配线：presets / agent_factory / prompts / state / tools / main |
| [rag](rag.html) | `engine/app/rag/` | 入库链与检索链，两条腿检索 + RRF + 重排 |
| [middleware](middleware.html) | `engine/app/middleware/` | 模型容错、工具过滤、上下文预算、技能渐进披露 |
| [memory](memory.html) | `engine/app/memory/` | 常驻规则落 PG，按 (user_id, preset) 分域 |
| [mcp](mcp.html) | `engine/app/mcp/` | MCP 客户端与注册表同步 |
| [deliverables](deliverables.html) | `engine/app/deliverables/` | 生成报告 + 申请发布两个工具 |
| [sandbox](sandbox.html) | `engine/app/sandbox/` | 规格校验 / 子进程监工 / 渲染脚本 |
| [subagents-callmap](subagents-callmap.html) | `engine/app/subagents/` | 同步子代理、异步深研、replan 审批 |
| [presets-custom](presets-custom.html) | `engine/app/custom_presets.py` + `engine/presets_custom/` | yaml 白名单校验、坏文件跳过不崩、合并进 PRESETS |

### platform（Java Spring Boot，:8080）

| 图 | 对应包 | 一句话 |
|---|---|---|
| [web](web.html) | `web/` | ChatController(SSE) / DocController(上传) / DebugController(故障开关) |
| [engine](engine.html) | `engine/` | EngineClient：Java 调 Python 的唯一出口 |
| [business](business.html) | `business/` | 取数与工单服务 + Resilience4j 熔断舱壁 + 故障注入 |
| [config](config.html) | `config/` | McpConfig：把 @Tool 方法注册成 MCP 工具 |
| [registry](registry.html) | `registry/` | 工具注册中心：启停、暴露面、推送 engine 重载 |
| [gate](gate.html) | `gate/` | 决策台账 + HMAC 一次性通行证 |
| [deliverable](deliverable.html) | `deliverable/` | 产物校验入库、按组发布、签名下载 |
| [eval](eval.html) | `eval/` | 评测 run 与用例落库、查询 |
| [admin-console](admin-console.html) | `static/admin/` | 同源六 tab：人门写操作、只读查询、fail-loud 横幅 |

### 跨层全景

| 图 | 一句话 |
|---|---|
| [engine-callflow](engine-callflow.html) | 一次提问的完整时序（主链） |
| [engine-branches](engine-branches.html) | 工具四条分支的时序 |
| [stage6-code](stage6-code.html) | 阶段6 新增代码的两层分工 |
| [billing-chain](billing-chain.html) | 阶段7 计费链路：engine 最外层中间件 → platform 整数微元账 |
| [checkpoint-forms](checkpoint-forms.html) | 阶段7 checkpoint 两形态：dev pckl vs 部署 PG（scripts/pg_checkpoint_demo.py 数行证据） |

## 三、看图的两个提醒

1. **两种箭头别混**：装配期的"登记/挑选"（谁 import 谁）与运行期的"调用"（谁真的执行谁）不是一回事。
   `agent_factory` 里全是前者——它一行真调用都没有。
2. **两个地址别混**：`PLATFORM_BASE_URL=:8080` 走普通 REST（上传字节、取通行证、拉注册表、审批闸门）；
   `PLATFORM_MCP_URL=:8080/mcp` 走 MCP（模型要调的业务能力）。

## 四、配套文字

- 每张图的"为什么这么设计"文字讲解：见各阶段 wiki（docs/wiki/）与设计文档（docs/design/）。
- [wiki](../wiki/)：按阶段的技术导读（00 环境 → 10 沙箱交付 → 11 阶段7 包装 → 12 部署形态）。