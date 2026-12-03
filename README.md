# agent-workbench（OpsIntel 企业运营调研与交付工作台）

> 本仓库是**自建项目**（不是教材仓库本体）。教材仓库（库外本地参照）只作教材参照。
> 设计文档：../Agent实习项目路线.md（架构/门禁）、../Agent项目产品定义.md（主题/功能/评测）。
> 注释规范：全中文注释，解释"为什么"；文件头标注所属阶段与教材仓库参照路径。

## 目录与职责（方案 B：Java 平台后端 + Python Agent 引擎）

```
agent-workbench/
├─ platform/   Java Spring Boot 平台后端：对外唯一入口(SSE 代理)、auth/registry/gateway/business/evalstore（逐阶段长出来）
├─ engine/     Python LangGraph Agent 引擎：graph/工具/RAG/沙箱（逐阶段长出来），不对外暴露
├─ eval/       评测集与跑分脚本（阶段 2 起）
├─ frontend/   React 前端（阶段 7 包装）
├─ infra/      数据库初始化等基础设施脚本
└─ docker-compose.yml  本地 Postgres + Redis
```

## 在 IDE 里观看本项目

- **Java 部分**：IDEA → Open → 选 `agent-workbench/platform` 目录（识别 pom.xml 自动导入 Maven）。
  不需要 Spring Initializr 向导：pom.xml 已由 agent 写好。外部写盘后 IDEA 会自动同步（必要时 File → Reload All from Disk）。
- **Python 部分**：PyCharm/VS Code 打开 `agent-workbench/engine`；或 IDEA 装 Python 插件后把 engine 作为模块附加。
- 想一个窗口看全部：IDEA 打开 `agent-workbench` 根目录，再在 Maven 面板添加 platform/pom.xml。

## 本地运行（G1 骨架）

```powershell
docker compose up -d                 # 起 Postgres(双库) + Redis
cd engine; uv sync                   # 装 Python 依赖
copy .env.example .env               # 填模型 key 与 DATABASE_URI
uv run langgraph dev --n-jobs-per-worker 5   # engine :2024（并发参数是教材仓库的硬约束教训）
cd ../platform; mvn spring-boot:run  # platform :8080
# 验证：curl -N -X POST http://127.0.0.1:8080/api/chat -H "Content-Type: application/json" -d "{\"message\":\"SKU-001 库存多少?\"}"
```

## 阶段地图（门禁制，不按日期）

- 阶段 1（当前 G1）：SSE 流式对话 + 一个工具调用 + checkpoint 落 Postgres。
- 阶段 2：RAG + 评测集；阶段 3：Java 业务库 + MCP + 注册中心 + Decision Gate；阶段 4：韧性数字；
  阶段 5：多智能体 + 记忆 + agent 三层切换；阶段 6：沙箱交付物；阶段 7：看板/包装/最小投递版。
