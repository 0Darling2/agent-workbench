-- Postgres 首次启动时执行：建双库。
-- opsintel_platform：业务表/工具与agent注册/评测结果/计费/决策台账（Java 侧所有）。
-- opsintel_engine：LangGraph checkpoint + Store（Python 侧所有）。
CREATE DATABASE opsintel_platform;
CREATE DATABASE opsintel_engine;
