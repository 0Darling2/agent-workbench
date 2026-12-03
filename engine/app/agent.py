"""主 graph（阶段 1 / G1）。

职责：一个带工具的最小 ReAct agent，作为 langgraph.json 注册的 opsintel graph。
为什么用 langchain.agents.create_agent：langchain 1.x 的标准 agent 工厂，
  自带"模型↔工具"循环与消息状态；教材仓库 用 deepagents 在其上加规划/文件系统/子代理，
  我们阶段 5 再演进到那一步，G1 保持最小可解释。
checkpoint 不在这里配：langgraph-api 明确拒绝 graph 自带 checkpointer（ValueError），
  官方路径是 POSTGRES_URI 环境变量——服务器内置持久化据此连 PG 自动建表（G1 断言 3 依赖）。
  注意不是 DATABASE_URI：dev 会把它覆写成 ":memory:" 给 inmem runtime 自用。
"""

import os

from langchain.agents import create_agent
from langchain_openai import ChatOpenAI

from app.tools import lookup_inventory

# 模型配置全走环境变量：换供应商/换模型只改 .env，不改代码（阶段 5 的模型 override 也复用这条路径）
_model = ChatOpenAI(
    base_url=os.environ["OPENAI_BASE_URL"],
    api_key=os.environ["OPENAI_API_KEY"],
    model=os.environ.get("MODEL_NAME", "deepseek-chat"),
    temperature=0,  # 调研/数值场景要可复现，评测集才有意义
)

# system prompt 先给最小人设；阶段 5 起由 preset 注入（agent 可切换的三层之一）
agent = create_agent(
    model=_model,
    tools=[lookup_inventory],
    system_prompt=(
        "你是 OpsIntel 运营分析助手。回答库存/周转问题时必须调用 lookup_inventory 工具，"
        "不得编造数值；工具返回桩数据时如实说明。"
    ),
)
