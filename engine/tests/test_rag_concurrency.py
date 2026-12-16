# RAG 并发加固单测（P1/P2/P3，裁决 m11641；阶段 8 并发方案 A1+A2）。
# 打的是三类"沉默故障"：
#   P3 重试壳——退避节奏错（0 次/10 次重试）、耗尽不抛 EmbedUnavailableError 而是裸漏 Exception；
#   P1 并发闸——超额不 429（闸形同虚设）或 finally 漏 release（闸被占死，之后全员 429=更恶劣的沉默故障）；
#   P2 重建锁——排队超时不抛 RebuildBusyError（请求挂死）或 api 层不转 503（用户看到裸 500 栈）。
# 为什么用 sys.modules 桩 + importlib 按文件加载（conftest 同款纪律）：
#   app.rag 包 __init__ 会建 Chroma 客户端——单测只钉并发语义，不拖起存储层与外部依赖。
from __future__ import annotations

import sys
import threading
import types

import pytest
from fastapi import HTTPException

from conftest import ENGINE_ROOT, load_module_from_file


def _stub_pkg(monkeypatch: pytest.MonkeyPatch) -> None:
    """把 app / app.rag 包与 store/chunking/retrieve 三个重依赖换成哑桩（monkeypatch 自动还原）。
    为什么桩里只放被测代码 import 期用到的名字：ingest/api 在函数体里才碰 store，import 期零调用，
    哑对象足够；真放实现反而让单测偷偷依赖存储层。"""
    app_pkg = types.ModuleType("app")
    app_pkg.__path__ = []  # 标记成包：from app.rag import x 才能走属性查找
    rag_pkg = types.ModuleType("app.rag")
    rag_pkg.__path__ = []
    store = types.ModuleType("app.rag.store")
    store.list_documents = lambda *a, **k: {"documents": []}
    store.get_collection = lambda *a, **k: None
    store.rebuild_bm25 = lambda *a, **k: None
    chunking = types.ModuleType("app.rag.chunking")
    chunking.split_markdown = lambda text: [text]
    retrieve = types.ModuleType("app.rag.retrieve")
    retrieve.search = lambda *a, **k: {"hits": [], "reranked": False}
    rag_pkg.store = store
    for name, mod in [("app", app_pkg), ("app.rag", rag_pkg),
                      ("app.rag.store", store), ("app.rag.chunking", chunking),
                      ("app.rag.retrieve", retrieve)]:
        monkeypatch.setitem(sys.modules, name, mod)


@pytest.fixture()
def rag_mods(monkeypatch: pytest.MonkeyPatch):
    """装载真 embeddings/extract/ingest/api 四模块（依赖已打桩），返回 (embeddings, ingest, api)。"""
    _stub_pkg(monkeypatch)
    embeddings = load_module_from_file("app.rag.embeddings", ENGINE_ROOT / "app" / "rag" / "embeddings.py")
    load_module_from_file("app.rag.extract", ENGINE_ROOT / "app" / "rag" / "extract.py")
    ingest = load_module_from_file("app.rag.ingest", ENGINE_ROOT / "app" / "rag" / "ingest.py")
    api = load_module_from_file("app.rag.api", ENGINE_ROOT / "app" / "rag" / "api.py")
    return embeddings, ingest, api


def _req(api, **over):
    """构造合法 IngestReq（默认走 content 直通通道，不碰解析）。"""
    base = dict(user_id="u_test", thread_id="t_test", document_id="DOC-T",
                filename="t.md", content="测试正文")
    base.update(over)
    return api.IngestReq(**base)


# ---------- P3：重试壳 ----------

def test_retry_succeeds_after_transient_failures(rag_mods, monkeypatch):
    """瞬时故障两次后成功：重试壳必须吞掉抖动返回真值，且退避节奏=1s/2s（钉死 RETRY_BACKOFF_SECONDS）。"""
    embeddings, _, _ = rag_mods
    sleeps: list[float] = []
    monkeypatch.setattr("time.sleep", lambda s: sleeps.append(s))
    calls = {"n": 0}

    def flaky(text):
        calls["n"] += 1
        if calls["n"] < 3:
            raise ConnectionError("DashScope 抖动")
        return [0.1, 0.2]

    assert embeddings.call_with_retry(flaky, "q") == [0.1, 0.2]
    assert calls["n"] == 3          # 首试 + 2 次重试内成功
    assert sleeps == [1.0, 2.0]     # 退避节奏错=钉不住"瞬时限流窗口"的设计意图


def test_retry_exhausted_raises_embed_unavailable(rag_mods, monkeypatch):
    """恒失败：3 次全灭后必须抛 EmbedUnavailableError（api 层靠它转 503），不许裸漏原异常。"""
    embeddings, _, _ = rag_mods
    monkeypatch.setattr("time.sleep", lambda s: None)
    calls = {"n": 0}

    def always_down(text):
        calls["n"] += 1
        raise TimeoutError("上游超时")

    with pytest.raises(embeddings.EmbedUnavailableError) as ei:
        embeddings.call_with_retry(always_down, "q")
    assert calls["n"] == 3                    # 首试 + 2 重试，不多不少
    assert "上游超时" in str(ei.value)         # 原始错误进话术（排障要看得到根因）


# ---------- P1：/ingest 并发闸 ----------

def test_gate_rejects_over_limit_with_429(rag_mods):
    """闸满（2 名额被占）后第 3 个请求必须 429 + Retry-After——超额排队会拖垮 uvicorn 线程池（雪崩形态）。"""
    _, _, api = rag_mods
    assert api._INGEST_GATE.acquire(blocking=False)
    assert api._INGEST_GATE.acquire(blocking=False)
    try:
        with pytest.raises(HTTPException) as ei:
            api.ingest(_req(api), "1")
        assert ei.value.status_code == 429
        assert ei.value.headers["Retry-After"] == api._BUSY_RETRY_AFTER
        assert "上传通道忙" in ei.value.detail
    finally:
        api._INGEST_GATE.release()
        api._INGEST_GATE.release()


def test_gate_releases_on_success_and_on_error(rag_mods, monkeypatch):
    """finally 还名额：成功路径与异常路径之后，两个名额都必须重新可取。
    漏 release=闸被永久占死，之后所有上传 429——比不限流更恶劣的沉默故障。"""
    _, _, api = rag_mods
    monkeypatch.setattr(api, "ingest_document",
                        lambda *a, **k: {"document_id": "DOC-T", "chunks": 1})
    api.ingest(_req(api), "1")                       # 成功路径
    monkeypatch.setattr(api, "ingest_document",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("炸")))
    with pytest.raises(RuntimeError):
        api.ingest(_req(api), "1")                   # 异常路径
    assert api._INGEST_GATE.acquire(blocking=False)  # 两名额都还在
    assert api._INGEST_GATE.acquire(blocking=False)
    api._INGEST_GATE.release()
    api._INGEST_GATE.release()


def test_ingest_maps_dependency_errors_to_503(rag_mods, monkeypatch):
    """错误语义分层：EmbedUnavailableError（外部依赖）与 RebuildBusyError（重建排队超时）
    都必须转 503——它们是"服务端忙/坏"，不是调用方能修的 400，更不是崩了的 500。"""
    embeddings, ingest, api = rag_mods

    def raise_embed(*a, **k):
        raise embeddings.EmbedUnavailableError("向量化服务不可用（已重试 2 次）：x")

    def raise_busy(*a, **k):
        raise ingest.RebuildBusyError("BM25 重建排队超过 60s")

    monkeypatch.setattr(api, "ingest_document", raise_embed)
    with pytest.raises(HTTPException) as ei:
        api.ingest(_req(api), "1")
    assert ei.value.status_code == 503
    assert "向量化服务不可用" in ei.value.detail

    monkeypatch.setattr(api, "ingest_document", raise_busy)
    with pytest.raises(HTTPException) as ei:
        api.ingest(_req(api), "1")
    assert ei.value.status_code == 503


# ---------- P2：BM25 重建互斥锁 ----------

def test_rebuild_lock_busy_raises_not_hangs(rag_mods, monkeypatch):
    """锁被占时排队超时必须抛 RebuildBusyError（api 层再转 503），不许把请求挂死。
    测试把 60s 超时拧到 0.05s：钉的是语义（超时→抛），不是等真 60 秒。"""
    _, ingest, api = rag_mods
    monkeypatch.setattr(ingest, "_REBUILD_LOCK_TIMEOUT_SECONDS", 0.05)
    assert ingest._REBUILD_LOCK.acquire(blocking=False)   # 模拟另一线程正在重建
    try:
        with pytest.raises(ingest.RebuildBusyError):
            ingest.rebuild_index()
        with pytest.raises(HTTPException) as ei:          # api 层同款事实 → 503
            api.rebuild("1")
        assert ei.value.status_code == 503
    finally:
        ingest._REBUILD_LOCK.release()


def test_rebuild_lock_serializes_concurrent_rebuilds(rag_mods, monkeypatch):
    """正向语义：两线程同时重建必须串行（不互踩 store 临时文件），且锁最终释放不死锁。
    用假 store 桩记录"临界区并发在场数"峰值：锁有效则 peak 恒=1（互斥保证，确定性断言）；
    锁失效时两段 0.03s 睡眠大概率重叠→peak=2 当场戳穿。真 Chroma 不需要出场。"""
    _, ingest, _ = rag_mods
    store = sys.modules["app.rag.store"]
    inside = {"n": 0, "peak": 0}

    class FakeCollection:
        def get(self, include=None):
            inside["n"] += 1
            inside["peak"] = max(inside["peak"], inside["n"])
            import time as _t
            _t.sleep(0.03)          # 拉长临界区，让"没锁"的并发重叠可观测
            inside["n"] -= 1
            return {"ids": [], "documents": [], "metadatas": []}

    monkeypatch.setattr(store, "get_collection", lambda: FakeCollection())
    monkeypatch.setattr(store, "rebuild_bm25", lambda chunks: None)
    monkeypatch.setattr(ingest, "_REBUILD_LOCK_TIMEOUT_SECONDS", 5.0)

    errors: list[Exception] = []

    def worker():
        try:
            ingest.rebuild_index()
        except Exception as exc:  # noqa: BLE001 —— 收集回主线程断言
            errors.append(exc)

    ts = [threading.Thread(target=worker) for _ in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=10)
    assert not errors, f"串行重建不应抛错：{errors}"
    assert inside["peak"] == 1, "锁失效：两线程同时在临界区（peak>1）"
    # 锁已归还：测试结束后还能拿到（漏 release 会让后续全部卡死）
    assert ingest._REBUILD_LOCK.acquire(blocking=False)
    ingest._REBUILD_LOCK.release()
