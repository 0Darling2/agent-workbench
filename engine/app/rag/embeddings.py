# 向量化客户端（阶段 2 / G2）。职责：文本→1024 维稠密向量（DashScope text-embedding-v3）。
# 为什么走 OpenAI 兼容协议：与主模型同一把百炼 key、同一个 base_url（用户裁决 m00362），
# 不引第二套 SDK；dimensions=1024 是 v3 的默认满维，余弦相似度区分度最好。
# 为什么 chunk_size=10：DashScope 兼容模式单请求 embedding 条数上限 10，超了 400。
import os

from langchain_openai import OpenAIEmbeddings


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