# 语料入库脚本（阶段 2 / G2）。职责：把 data/corpus 30 篇经 platform 上传口灌进 RAG 双索引。
# 为什么经 platform 而不是直打 engine：架构红线"engine 不对外"，入库与上传同走唯一出口；
#   评测脚本检索走 engine 内部口是本地工具行为（不经浏览器），二者边界在 wiki/03 讲清。
# 隔离声明：owner 从文档头读（生成器写的），thread 统一 t_eval_<owner>（与评测集 normal 用例一致）。
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
PLATFORM = "http://127.0.0.1:8080"


def main() -> None:
    files = sorted((ROOT / "data" / "corpus").glob("*.md"))
    with httpx.Client(timeout=120) as client:
        for f in files:
            text = f.read_text(encoding="utf-8")
            owner = next(ln.split(":", 1)[1].strip()
                         for ln in text.splitlines() if ln.startswith("owner:"))
            resp = client.post(
                f"{PLATFORM}/api/docs",
                files={"file": (f.name, text.encode("utf-8"), "text/markdown")},
                data={"userId": owner, "threadId": f"t_eval_{owner}"},
            )
            resp.raise_for_status()
            print(f"{f.name} -> {resp.json()}")
    print(f"ingested {len(files)} docs")


if __name__ == "__main__":
    main()