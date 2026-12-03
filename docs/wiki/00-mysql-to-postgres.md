# 00 · 给只学过 MySQL 的你：Postgres 上手对照（阶段 0 导读）

> 结论先行：**面试八股不用换**。八股主战场仍是 MySQL/InnoDB（索引、事务、锁、MVCC、日志），
> 这些概念在 Postgres 里全部存在且名字大多相同。本项目用 Postgres 是**生态原因**，不是要你转 DBA：
> LangGraph 官方 checkpointer 只有 Postgres/SQLite 实现；教材仓库同库可对照。
> 面试被问"为什么 Postgres"，答这两句 + "业务 SQL 与 MySQL 九成相同，迁移成本我实测过"即可，反而是加分叙事。

## 本项目里你会碰到的差异（够用了，其余遇到再查）

| 事项 | MySQL | Postgres（本项目用法） |
|---|---|---|
| 连接 | `mysql -u root -p`，3306 | `psql -U postgres -h 127.0.0.1`，5432；口令 opsintel（本地） |
| 建库 | `CREATE DATABASE x;` | 相同；本项目 infra/init-db.sql 建双库 |
| 自增主键 | `AUTO_INCREMENT` | `GENERATED ALWAYS AS IDENTITY`（或 serial） |
| 存在则更新 | `ON DUPLICATE KEY UPDATE` | `ON CONFLICT (col) DO UPDATE` |
| JSON 列 | JSON | `jsonb`（可索引，注册中心 metadata/决策台账 payload 用它） |
| 字符串拼接 | `CONCAT()` | `||` 或 CONCAT 均可 |
| 分页 | `LIMIT n OFFSET m` | 相同 |
| 事务/隔离 | InnoDB MVCC | 同样 MVCC；差异：PG 无 undo log、靠 vacuum 回收死元组（八股若问 PG 才背这条） |
| 索引 | B+Tree | B-tree（默认）；概念题答案可迁移 |
| Java 侧 | JDBC/JPA | **完全相同**：换驱动与 dialect 即可，Spring Data JPA 自动适配 |
| 客户端 GUI | Navicat 等 | Navicat/DBeaver 同样支持 PG |

## 为什么 checkpoint 必须落库（本项目核心概念，比 SQL 差异重要十倍）

LangGraph 每步把 state（消息历史/执行位置/interrupt 停点）写库 = 游戏存档。
有存档：审批 interrupt 可以跨请求等你点批准、服务重启可续、断线可重连。
无存档（内存）：重启即失忆，Decision Gate 的 L2 人工裁决无法成立。
表由 langgraph dev 读 DATABASE_URI 自动创建，你不用手写 DDL——但要去库里 `\dt` 看一眼认识它们。

## 上手三条命令（装好后）

```powershell
$env:PGPASSWORD='opsintel'
& 'F:\devtools\PostgreSQL\16\bin\psql.exe' -U postgres -h 127.0.0.1 -c '\l'          # 看双库在不在
& 'F:\devtools\PostgreSQL\16\bin\psql.exe' -U postgres -h 127.0.0.1 -d opsintel_engine -c '\dt'   # 跑过 G1 后看 checkpoint 表
```
