# 语料入库脚本（阶段 2 / G2；批量重建开关 = E4 后优化）。职责：把 data/corpus 30 篇经 platform 上传口灌进 RAG 双索引。
# 为什么经 platform 而不是直打 engine：架构红线"engine 不对外"，入库与上传同走唯一出口；
#   评测脚本检索走 engine 内部口是本地工具行为（不经浏览器），二者边界在 wiki/03 讲清。
# 隔离声明：owner 从文档头读（生成器写的），thread 统一 t_eval_<owner>（与评测集 normal 用例一致）。
# 批量重建开关：逐篇 rebuild=false 只写 Chroma，循环结束调 /api/docs/rebuild 一次 → 30 次全量重建压成 1 次。
# JWT 上线（2026-12）：/api/docs/** 在认证拦截名单——按 owner 真登录带各自 Bearer 头（谁的文档谁上传，
#   文档归属=令牌身份）；rebuild 用 admin 令牌（管理动作不归属任何 owner）。body 的 userId 仅作
#   auth.enabled=false 时的回退（服务端 attribute 优先）。演示账号=infra/migrations/V9__app_user.sql 种子。
import os
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
# 地址可被环境变量覆盖：部署形态（容器栈）的 platform 在宿主 18080，dev 形态在 8080。
# 默认值保持 8080 = dev 零影响；容器栈灌语料时 $env:PLATFORM_URL="http://127.0.0.1:18080"（wiki/12 §10）。
PLATFORM = os.environ.get("PLATFORM_URL", "http://127.0.0.1:8080")

AUTH_ACCOUNTS = {
    "u_ops_alice": ("alice", "alice123"),
    "u_wh_bob": ("bob", "bob123"),
    "u_fin_carol": ("carol", "carol123"),
    "u_admin": ("admin", "admin123"),
}
_tokens: dict[str, str] = {}


def login(client: httpx.Client, user_id: str) -> str:
    """按身份真登录取 JWT（缓存）：30 篇三个 owner，各自登录一次。"""
    if user_id not in _tokens:
        username, password = AUTH_ACCOUNTS[user_id]
        r = client.post(f"{PLATFORM}/api/auth/login",
                        json={"username": username, "password": password})
        r.raise_for_status()
        _tokens[user_id] = r.json()["token"]
    return _tokens[user_id]


def main() -> None:
    files = sorted((ROOT / "data" / "corpus").glob("*.md"))
    with httpx.Client(timeout=120) as client:
        for f in files:
            text = f.read_text(encoding="utf-8")
            owner = next(ln.split(":", 1)[1].strip()
                         for ln in text.splitlines() if ln.startswith("owner:"))
            resp = client.post(
                f"{PLATFORM}/api/docs",
                headers={"Authorization": f"Bearer {login(client, owner)}"},
                files={"file": (f.name, text.encode("utf-8"), "text/markdown")},
                # rebuild=false：批量模式逐篇只写 Chroma，跳过 BM25 全量重建（批末统一重建一次）
                data={"userId": owner, "threadId": f"t_eval_{owner}", "rebuild": "false"},
            )
            resp.raise_for_status()
            print(f"{f.name} -> {resp.json()}")
        # 批末统一重建 BM25 一次（O(N²)→O(N)）：此时全库 chunk 已就位，IDF 按完整语料算，无漂移；
        # /api/docs/rebuild 也在拦截名单——rebuild 是全局管理动作，用 admin 令牌
        rb = client.post(f"{PLATFORM}/api/docs/rebuild",
                         headers={"Authorization": f"Bearer {login(client, 'u_admin')}"})
        rb.raise_for_status()
        print(f"ingested {len(files)} docs; BM25 rebuilt once -> {rb.json()}")


if __name__ == "__main__":
    main()