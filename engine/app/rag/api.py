# engine 内部 REST 路由（阶段 2 / G2；阶段 8 文档摄入增强加 base64 二进制通道）。
# 职责：RAG 入库/检索的内部契约面（只许 platform 与本地评测调）。
# 架构红线：engine 不对外——本路由挂在内网 :2024，浏览器只碰 platform :8080（SSE/上传/评测查询都经它）。
# 契约②：双向 REST 带 X-Contract-Version；本阶段版本=1，platform 侧校验同值（DTO 阶段 3 立全）。
# 版本纪律：加可选字段（content_b64）= 向后兼容演进，不升版本号——老调用方只传 content 照常工作；
#   哪天改既有字段语义/删字段才升 2 并双轨过渡。
# 并发加固（P1，裁决 m11641）：/ingest 加信号量并发闸（上限 2）——入库链是"embedding 外部调用
#   + 全量重建 + Chroma sqlite 写"的重活，多用户同时上传若无闸会 N 路并发挤爆外部依赖配额并
#   把重建锁队列拉长；超额立即 429 + Retry-After（诚实报忙不排队，与沙箱 SANDBOX_BUSY 同哲学）。
#   为什么上限 2 与沙箱闸对齐：本机是单副本 dev/部署演示形态，2 是"两人同时传都不等、第三人如实
#   被告知稍后"的体感平衡点；不是容量测算出来的魔法数（要调就改 _INGEST_GATE_LIMIT 一处）。
# 错误语义分层：400=调用方能修（坏文件/契约不符）；429=服务端忙（并发闸/重建排队）；
#   503=外部依赖不可用（embedding 重试耗尽）——三档话术都中文、都给下一步动作。
import base64
import binascii
import threading

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

from app.rag.embeddings import EmbedUnavailableError
from app.rag.extract import ExtractError, extract_text
from app.rag.ingest import RebuildBusyError, ingest_document, rebuild_index
from app.rag.retrieve import search
from app.rag.store import list_documents

router = APIRouter(prefix="/internal/rag")
CONTRACT_VERSION = "1"

# P1 并发闸：同时最多 2 个 /ingest 在执行；第三个立即 429。模块级单例=进程内计数（单副本形态）。
_INGEST_GATE_LIMIT = 2
_INGEST_GATE = threading.Semaphore(_INGEST_GATE_LIMIT)
# 429/503 时给前端的 Retry-After 秒数：闸满说明有重活在跑，5s 后大概率有空位（单次入库秒级）。
_BUSY_RETRY_AFTER = "5"


class IngestReq(BaseModel):
    """入库请求：隔离三元组由调用方（platform/评测脚本）声明，阶段 3 换认证注入。
    rebuild：批量重建开关（默认 True 单篇即时重建）；批量灌库传 False 只写 Chroma，批末调 /rebuild 一次。
    正文两选一（阶段 8）：content=已解码文本（评测/批量灌库脚本走这条，零改动兼容）；
    content_b64=原始字节的 base64（platform 上传转发走这条）——解析判型在 engine（extract.py），
    platform 不碰字节语义，两侧职责干净。两个都给以 content_b64 优先（二进制是更原始的事实）。"""
    user_id: str
    thread_id: str
    document_id: str
    filename: str
    content: str = ""
    content_b64: str | None = None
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
    # P1 并发闸：非阻塞拿名额，拿不到立即 429（不排队——排队的请求会把 uvicorn 工作线程占满，
    # 反而拖垮 /search 与对话链，这就是"雪崩"在本项目的真实形态）。
    if not _INGEST_GATE.acquire(blocking=False):
        raise HTTPException(429, f"上传通道忙：同时最多 {_INGEST_GATE_LIMIT} 篇入库，请 {_BUSY_RETRY_AFTER} 秒后重试",
                            headers={"Retry-After": _BUSY_RETRY_AFTER})
    try:
        content = _resolve_content(req)
        return ingest_document(req.user_id, req.thread_id, req.document_id,
                               req.filename, content, req.rebuild)
    except EmbedUnavailableError as exc:
        # P3：向量化重试耗尽=外部依赖故障，503 如实报（不是调用方能修的 400，也不是本服务崩的 500）
        raise HTTPException(503, str(exc), headers={"Retry-After": _BUSY_RETRY_AFTER}) from None
    except RebuildBusyError as exc:
        # P2：重建锁排队超时（60s 没轮到）=系统病态，503 诚实报忙
        raise HTTPException(503, str(exc), headers={"Retry-After": _BUSY_RETRY_AFTER}) from None
    finally:
        _INGEST_GATE.release()   # 成败都还名额：漏还会把闸永久占死（比拒绝更糟的静默故障）


def _resolve_content(req: IngestReq) -> str:
    """正文两通道的汇合点：content_b64（原始字节）优先走解析判型，content（已解码文本）直通。
    为什么解析错误翻 400 而不是 500：坏文件/扫描版 PDF 是调用方能修的问题（业务错），
    服务端没崩——话术原样透传（extract.py 的 ExtractError 都是给人看的中文）。"""
    if req.content_b64:
        try:
            raw = base64.b64decode(req.content_b64, validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(400, "content_b64 不是合法 Base64 编码") from None
        try:
            return extract_text(req.filename, raw)
        except ExtractError as exc:
            raise HTTPException(400, str(exc)) from None
    if not req.content:
        raise HTTPException(400, "content 与 content_b64 至少要给一个（正文两选一，见 IngestReq 注释）")
    return req.content


@router.post("/rebuild")
def rebuild(x_contract_version: str | None = Header(None)) -> dict:
    """批末统一重建 BM25：批量灌库（逐篇 rebuild=False）结束后调一次，把 N 次全量重建压成 1 次。
    单篇上传走 /ingest 默认即时重建，不需要调本端点。P2：排队超时转 503 诚实报忙。"""
    _check_contract(x_contract_version)
    try:
        return rebuild_index()
    except RebuildBusyError as exc:
        raise HTTPException(503, str(exc), headers={"Retry-After": _BUSY_RETRY_AFTER}) from None


@router.post("/search")
def search_api(req: SearchReq, x_contract_version: str | None = Header(None)) -> dict:
    _check_contract(x_contract_version)
    # E4：去 thread 腿，按 user+document 隔离（thread_id 兼容保留但不参与过滤）
    try:
        return search(req.user_id, req.query, req.top_k, req.document_ids)
    except EmbedUnavailableError as exc:
        # P3：查询向量化重试耗尽=外部依赖故障，503 如实报——绝不降级成空结果
        # （空 hits 会被上层误读成"查无此文"，把依赖故障伪装成业务事实=沉默故障）
        raise HTTPException(503, str(exc), headers={"Retry-After": _BUSY_RETRY_AFTER}) from None


@router.get("/documents")
def documents_api(user_id: str, x_contract_version: str | None = Header(None)) -> dict:
    """门户「我的文档」列表（裁决 m09369）：platform GET /api/docs?userId= 代理到这里。
    只读、按 user 腿隔离；chunk 数让界面能显示"传进去几块"，验收上传是否真落索引。"""
    _check_contract(x_contract_version)
    return {"user_id": user_id, "documents": list_documents(user_id)}