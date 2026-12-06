"""子代理包（阶段 5）：definitions=两个同步子代理实体；task_tool=主代理的派发工具。

为什么分包：子代理是"独立的小 agent"，与主代理的工具（app/tools.py）分开存放，
  避免把派发机制和业务工具混在一个文件里（职责分离，便于讲解与测试）。
异步后台研究（deep_research graph + start/check 工具）在步骤4 加入本包。
"""
