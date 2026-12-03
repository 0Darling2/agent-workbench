# 02 G1 验收记录（阶段 1 通过）

验收时间：2026-12-04 凌晨。三条断言全过：

| 断言 | 内容 | 结果 |
|---|---|---|
| 1 | platform(:8080) 代理 engine(:2024) SSE 流完整返回 | PASS（约 1.2 万字符流） |
| 2 | 工具真被调用（回复含桩 marker [G1-STUB]） | PASS |
| 3 | 重启 engine 后旧会话完整恢复（问句+工具回复都在） | PASS（thread 01a23cb7-c4a1-7238-b4be-4111fc1a96a4） |

## 断言 3 为什么是"重启恢复"而不是"PG 落库"（用户裁决 m00876）

- 公开 `langgraph dev` 全版本固定 inmem runtime：checkpoint 落 `engine/.langgraph_api/*.pckl`
  （每 10s 刷盘，重启可恢复）；PG 落库只属部署形态（postgres runtime 包不公开发行，只随 Docker 镜像）。
- 排除过的绕路（详见 wiki/01 第 5 节）：内部 cli `--runtime-edition postgres`（缺包）、
  graph 自绑 PostgresSaver（langgraph-api ValueError 拒绝）、`POSTGRES_URI`（仅部署形态生效）。
- PG 落库验收留阶段 7 部署形态（Docker langgraph up 或云部署）再补；教材同款约定。
- 面试叙事：持久化机制分"开发形态/部署形态"是 LangGraph 的产品设计，不是缺陷；
  我们能讲清 checkpoint 谁写、写哪、重启怎么恢复，比背"落 PG"三个字值钱。

## 验收链路（复跑方法）

1. 常驻后台 job 起三服务：`scripts/run-postgres.ps1` → `scripts/run-engine.ps1` → `scripts/run-platform.ps1`
   （Redis 是 Windows 服务自启；job 结束会整树回收子进程，见 wiki/01 第 7 节）。
2. `scripts/g1-check.ps1`：断言 1+2，并把流首 `event:thread` 的会话 id 存 `var/g1-thread.txt`。
3. 重启 engine（kill 旧 job 重跑 run-engine.ps1）。
4. `scripts/g1-recovery.ps1`：经 platform `GET /api/threads/{id}/history` 断言旧对话仍在 → G1 PASS。

## 本阶段新增的平台接口（阶段 3 前端复用）

- `POST /api/chat`：流首注入 `event:thread` 事件携带会话 id（前端续聊靠它）。
- `GET /api/threads/{id}/history`：透传 engine checkpoint 快照列表（engine 不对外红线不破）。