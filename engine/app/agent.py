"""主 graph（阶段 1 / G1）。

职责：一个带工具的最小 ReAct agent，作为 langgraph.json 注册的 opsintel graph。
为什么用 langchain.agents.create_agent：langchain 1.x 的标准 agent 工厂，
  自带"模型↔工具"循环与消息状态；教材仓库 用 deepagents 在其上加规划/文件系统/子代理，
  我们阶段 5 再演进到那一步，G1 保持最小可解释。
checkpoint 不在这里配：langgraph-api 明确拒绝 graph 自带 checkpointer（ValueError）。
  形态裁决（m00876）：公开 dev 固定 inmem runtime，快照落 engine/.langgraph_api/*.pckl（重启可恢复，
  G1 断言 3 验它）；PG 落库属部署形态（POSTGRES_URI 仅部署生效，阶段 7 再验）。
阶段 2 起挂 search_docs 工具：制度/政策类问题走 RAG 检索，数值类问题走 lookup_inventory（阶段 3 换真业务）。
"""

import os

from langchain.agents import create_agent
from langchain_openai import ChatOpenAI

from app.tools import lookup_inventory, search_docs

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
    tools=[lookup_inventory, search_docs],
    system_prompt=(
        "你是 OpsIntel 运营分析助手。回答库存/周转数值问题时必须调用 lookup_inventory 工具；"
        "回答制度/政策/口径类问题时必须调用 search_docs 工具并引用检索到的原文；"
        "不得编造数值或条文；工具返回桩数据或空结果时如实说明。"
    ),
)
