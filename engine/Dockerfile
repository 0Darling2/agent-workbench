# engine 部署镜像（部署形态 Docker 化，wiki/12 §10）。
# 职责：LangGraph agent 引擎（四个 graph + RAG + 沙箱）容器化。
# 红线不变：engine 不对外——compose 里不给 ports，只有 platform 经内网 http://engine:2024 访问。
# 为什么镜像里跑的仍是 langgraph dev：本项目的 dev 服务器就是运行时本体（checkpoint 落
#   .langgraph_api/*.pckl，裁决 m00876）；"部署形态"指交付打包与编排方式（镜像+compose），
#   不是换 langgraph-api 生产镜像（那需要 LangSmith 授权，超出教学项目边界，如实记录）。
# 为什么 /app/engine 这个路径：app/rag/store.py 以自身位置向上三级推导 ENGINE_DIR，
#   .chroma/.bm25/.langgraph_api 都落在它下面——目录层级必须与仓库 engine/ 一致，卷才挂得对。
FROM python:3.12-slim

# uv 用 pip 从阿里云装（不走 ghcr COPY——那条路依赖代理，境内直连阿里云更稳）
ENV PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/ \
    UV_DEFAULT_INDEX=https://mirrors.aliyun.com/pypi/simple/ \
    PYTHONUNBUFFERED=1 \
    PYTHONUTF8=1
RUN pip install --no-cache-dir uv

WORKDIR /app/engine
# 先只拷依赖清单：uv 依赖层单独缓存（改代码不重装依赖）。
# --no-install-project：本项目无 build-system（代码直接从工作目录 import），只装第三方依赖。
# --no-dev：dev 组（pytest 等）不进部署镜像。
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
ENV PATH="/app/engine/.venv/bin:$PATH"

# 代码与 preset（.dockerignore 排除 .env/索引目录/缓存——密钥绝不进镜像层）
COPY . .
# langgraph.json 声明 "env": ".env"：给一个不含任何真值的占位文件，
# 真实配置由 compose 的 env_file + environment 注入进程环境（密钥不落镜像）。
RUN printf '# 运行时环境变量由 docker-compose 注入，本文件仅为满足 langgraph.json 的 env 声明\n' > .env

EXPOSE 2024
# 与 run-engine.ps1 同参：--n-jobs-per-worker 5（默认 1 会堵异步子代理，AGENTS §3 红线）
# --no-reload（防刷盘文件触发误重载）--no-browser（容器里没有浏览器）
# --host 0.0.0.0（默认只绑 127.0.0.1，容器网络里 platform 就够不着了）
CMD ["langgraph", "dev", "--host", "0.0.0.0", "--port", "2024", "--n-jobs-per-worker", "5", "--no-browser", "--no-reload"]
