# engine 自定义 FastAPI 应用（阶段 2 / G2）。职责：给 langgraph dev 挂内部 REST 面（RAG 路由）。
#教材仓库参照：langgraph.json 的 http.app=./app/main.py:app 同款机制——
# langgraph 服务器把自己的 graph API 挂到这个 app 上，内部路由与 graph API 同端口共存。
from fastapi import FastAPI

from app.rag.api import router as rag_router

app = FastAPI(title="OpsIntel engine internal API")
app.include_router(rag_router)