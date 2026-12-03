# engine 内部 REST 路由（阶段 2 / G2）。职责：RAG 入库/检索的内部契约面（只许 platform 与本地评测调）。
# 架构红线：engine 不对外——本路由挂在内网 :2024，浏览器只碰 platform :8080（SSE/上传/评测查询都经它）。
# 契约②：双向 REST 带 X-Contract-Version；本阶段版本=1，platform 侧校验同值（DTO 阶段 3 立全）。
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

from app.rag.ingest import ingest_document
from app.rag.retrieve import search

router = APIRouter(prefix="/internal/rag")
CONTRACT_VERSION = "1"


class IngestReq(BaseModel):
    """入库请求：隔离三元组由调用方（platform/评测脚本）声明，阶段 3 换认证注入。"""
    user_id: str
    thread_id: str
    document_id: str
    filename: str
    content: str


class SearchReq(BaseModel):
    """检索请求：document_ids 可选=再收窄到指定文档（引用溯源场景）。"""
    user_id: str
    thread_id: str
    query: str
    top_k: int = 5
    document_ids: list[str] | None = None


def _check_contract(v: str | None) -> None:
    """契约版本不符直接 400：宁可显式失败也不要静默错配（契约测试的运行时防线）。"""
    if v != CONTRACT_VERSION:
        raise HTTPException(400, f"X-Contract-Version must be {CONTRACT_VERSION}, got {v}")


@router.post("/ingest")
def ingest(req: IngestReq, x_contract_version: str | None = Header(None)) -> dict:
    _check_contract(x_contract_version)
    return ingest_document(req.user_id, req.thread_id, req.document_id,
                           req.filename, req.content)


@router.post("/search")
def search_api(req: SearchReq, x_contract_version: str | None = Header(None)) -> dict:
    _check_contract(x_contract_version)
    return search(req.user_id, req.thread_id, req.query, req.top_k, req.document_ids)