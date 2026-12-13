"""PG checkpoint 落库演示（阶段 7 / G7，路线 md:138 "PG checkpoint 落库演示"；无需 Docker）。

背景（裁决 m00876）：公开 langgraph dev 服务器固定 inmem 运行时，会话存档刷盘到
engine/.langgraph_api/*.pckl（重启可恢复，G1 断言3 验的就是它）；**PG 落库属部署形态**
（Docker 镜像里的 langgraph-api 用 POSTGRES_URI 走 PostgresSaver）。

本脚本证明部署形态那条腿真实可用：绕开 dev 服务器，直接用 PostgresSaver 绑一个
最小确定性 graph（不调模型、零成本），跑一轮 → 换全新连接重读状态 → 数库里的行。
"换全新连接重读"就是在模拟服务重启：如果状态只活在进程内存里，这一步必然读不到。

用法：uv run --project engine python scripts/pg_checkpoint_demo.py
前置：PG 在 :5432（scripts/run-postgres.ps1），库 opsintel_engine 存在（infra/init-db.sql）。
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

# 让脚本能 import engine 的 app 包（与 eval 脚本同款路径处理）
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))

import psycopg
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import MessagesState

# dev 服务器会把 DATABASE_URI 覆写成 :memory:，所以部署形态的连接串走独立键
# （与记忆表 RULES_DATABASE_URI 同一取舍：见 engine/.env 注释）
DB_URI = os.environ.get("CHECKPOINT_DATABASE_URI") or os.environ.get(
    "RULES_DATABASE_URI", "postgresql://postgres:opsintel@127.0.0.1:5432/opsintel_engine")


def _build_graph(checkpointer):
    """最小确定性 graph：echo 节点把用户消息原样加前缀回一条。不用模型——演示的是存档不是智能。"""
    def echo(state: MessagesState):
        last = state["messages"][-1].content
        return {"messages": [("ai", f"[PG-CHECKPOINT-DEMO] 已收到：{last}")]}

    g = StateGraph(MessagesState)
    g.add_node("echo", echo)
    g.add_edge(START, "echo")
    g.add_edge("echo", END)
    return g.compile(checkpointer=checkpointer)


def main() -> int:
    thread_id = f"demo-pg-{int(time.time())}"
    config = {"configurable": {"thread_id": thread_id}}

    # ---- 第一轮：建表（幂等）+ 跑一步，checkpoint 写进 PG ----
    with PostgresSaver.from_conn_string(DB_URI) as saver:
        saver.setup()   # 幂等建 checkpoints/checkpoint_blobs/checkpoint_writes 四表（G1 探针同款）
        graph = _build_graph(saver)
        out = graph.invoke({"messages": [HumanMessage("你好，落库演示")]}, config)
        print("第一轮回复:", out["messages"][-1].content)

    # ---- 第二轮：全新连接重读（模拟服务重启后恢复会话）----
    with PostgresSaver.from_conn_string(DB_URI) as saver2:
        state = saver2.get_tuple(config)
        if state is None:
            print("FAIL: 新连接读不到 checkpoint（没落库）")
            return 1
        msgs = state.checkpoint["channel_values"]["messages"]
        print(f"重启模拟恢复: {len(msgs)} 条消息, 末条 = {msgs[-1].content}")

        # 数一下这个 thread 在库里的物理行（硬证据：不是内存，是 PG 表里的行）
        with psycopg.connect(DB_URI) as conn:
            n_cp = conn.execute(
                "SELECT count(*) FROM checkpoints WHERE thread_id = %s", (thread_id,)).fetchone()[0]
            n_blob = conn.execute(
                "SELECT count(*) FROM checkpoint_blobs WHERE thread_id = %s", (thread_id,)).fetchone()[0]
        print(f"PG 行证据: checkpoints={n_cp} 行, checkpoint_blobs={n_blob} 行 (thread={thread_id})")
        ok = len(msgs) == 2 and n_cp > 0
        print("PG_CHECKPOINT_DEMO:", "PASS" if ok else "FAIL")
        return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
