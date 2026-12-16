# 向量化客户端（阶段 2 / G2）。职责：文本→1024 维稠密向量（DashScope text-embedding-v3）。
# 为什么走 OpenAI 兼容协议：与主模型同一把百炼 key、同一个 base_url（用户裁决 m00362），
# 不引第二套 SDK；dimensions=1024 是 v3 的默认满维，余弦相似度区分度最好。
# 为什么 chunk_size=10：DashScope 兼容模式单请求 embedding 条数上限 10，超了 400。
# 并发加固（P3，裁决 m11641）：embedding 是 RAG 链上唯一的外部 API 依赖，裸调无重试——
# DashScope 抖一下（限流/超时/连接重置）入库就整篇失败。加统一重试壳：首试 + 2 次退避重试，
# 仍失败抛 EmbedUnavailableError 由调用方转 503 诚实话术（fail-loud，不静默吞）。
# 为什么不无限重试：上传链要快速失败把实情告诉用户，不拖住前台（与沙箱并发闸同哲学）。
import os
import time

from langchain_openai import OpenAIEmbeddings

# 两次重试前的等待秒数（1s/2s 线性退避）。为什么不用指数长退避：embedding 单次调用本就秒级，
# 退避太长会让"上传→可搜"的体感劣化；两次足够盖住瞬时限流（429）窗口。
RETRY_BACKOFF_SECONDS = (1.0, 2.0)


class EmbedUnavailableError(RuntimeError):
    """向量化外部依赖重试耗尽仍不可用。api 层统一转 HTTP 503 + 中文话术。"""


def call_with_retry(fn, *args):
    """统一重试壳：fn 首试 + len(RETRY_BACKOFF_SECONDS) 次重试。
    入参：fn=embedding 客户端方法（embed_documents/embed_query）；出参=fn 原始返回。
    为什么 Exception 全收：外部依赖的错误形态五花八门（openai.RateLimitError/APIConnectionError/
    httpx 超时都是 Exception 子类），逐个列举反而会漏；重试壳的语义就是"再试一次"。"""
    last: Exception | None = None
    for wait in (0.0,) + RETRY_BACKOFF_SECONDS:
        if wait:
            time.sleep(wait)
        try:
            return fn(*args)
        except Exception as exc:  # noqa: BLE001 —— 重试壳故意全收，理由见上
            last = exc
    raise EmbedUnavailableError(
        f"向量化服务不可用（已重试 {len(RETRY_BACKOFF_SECONDS)} 次）：{last}") from last


def get_embeddings() -> OpenAIEmbeddings:
    """出参：可直接 embed_documents/embed_query 的客户端；配置全部来自 engine/.env。"""
    return OpenAIEmbeddings(
        model=os.getenv("EMBEDDING_MODEL", "text-embedding-v3"),
        base_url=os.getenv("OPENAI_BASE_URL"),
        api_key=os.getenv("OPENAI_API_KEY"),
        dimensions=1024,
        chunk_size=10,
        check_embedding_ctx_length=False,  # 中文按字符算长度会误截断，关掉 tiktoken 预检
    )