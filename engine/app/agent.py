"""主 graph 兼容入口（阶段 1–4 的实体已迁到 agent_factory，阶段 5 起这里只做转发）。

为什么保留本文件：历史脚本/文档引用 `app.agent:agent`；阶段5 把"一个 agent"演进成
  "一个工厂 + preset 配置 → 四个 graph"，实体在 app/agent_factory.py。
  保留薄转发层，避免旧引用断掉，同时让 langgraph.json 的入口指向工厂（单一事实来源）。
职责：导出默认 preset（运营分析）的 graph，名字仍叫 agent。
"""
from app.agent_factory import opsintel as agent

__all__ = ["agent"]
