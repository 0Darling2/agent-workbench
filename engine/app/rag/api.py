# engine 内部 REST 路由（阶段 2 / G2）。职责：RAG 入库/检索的内部契约面（只许 platform 与本地评测调）。
# 架构红线：engine 不对外——本路由挂在内网 :2024，浏览器只碰 platform :8080（SSE/上传/评测查询都经它）。
# 契约②：双向 REST 带 X-Contract-Version；本阶段版本=1，platform 侧校验同值（DTO 阶段 3 立全）。
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

from app.rag.ingest import ingest_document, rebuild_index
from app.rag.retrieve import search
from app.rag.store import list_documents

router = APIRouter(prefix="/internal/rag")
CONTRACT_VERSION = "1"


class IngestReq(BaseModel):
    """入库请求：隔离三元组由调用方（platform/评测脚本）声明，阶段 3 换认证注入。
    rebuild：批量重建开关（默认 True 单篇即时重建）；批量灌库传 False 只写 Chroma，批末调 /rebuild 一次。"""
    user_id: str
    thread_id: str
    document_id: str
    filename: str
    content: str
    rebuild: bool = True


class SearchReq(BaseModel):
    """检索请求：document_ids 可选=再收窄到指定文档（引用溯源场景）。
    E4 修订：隔离改 user+document 两元（用户裁决 m02936），thread_id 保留仅为向后兼容，检索不再用它过滤。"""
    user_id: str
    thread_id: str = ""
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
                           req.filename, req.content, req.rebuild)


@router.post("/rebuild")
def rebuild(x_contract_version: str | None = Header(None)) -> dict:
    """批末统一重建 BM25：批量灌库（逐篇 rebuild=False）结束后调一次，把 N 次全量重建压成 1 次。
    单篇上传走 /ingest 默认即时重建，不需要调本端点。"""
    _check_contract(x_contract_version)
    return rebuild_index()


@router.post("/search")
def search_api(req: SearchReq, x_contract_version: str | None = Header(None)) -> dict:
    _check_contract(x_contract_version)
    # E4：去 thread 腿，按 user+document 隔离（thread_id 兼容保留但不参与过滤）
    return search(req.user_id, req.query, req.top_k, req.document_ids)


@router.get("/documents")
def documents_api(user_id: str, x_contract_version: str | None = Header(None)) -> dict:
    """门户「我的文档」列表（裁决 m09369）：platform GET /api/docs?userId= 代理到这里。
    只读、按 user 腿隔离；chunk 数让界面能显示"传进去几块"，验收上传是否真落索引。"""
    _check_contract(x_contract_version)
    return {"user_id": user_id, "documents": list_documents(user_id)}