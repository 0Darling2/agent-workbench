# 阶段 2 数据生成器：零售域语料 30 文档 + 评测集 60 条（含越权用例）。
# 为什么用生成器而不是手写：ground truth 必须可复算——文档里的数字由同一套公式产出，
# 评测集的 expect 事实直接引用这些数字，改语料=改评测，永不失配（产品定义"最值钱设计"的文档腿）。
# 运行：uv run python scripts/gen_stage2_data.py（在仓库根；输出 data/corpus/*.md 与 data/eval/qa_set.json）。
# 确定性：全部内容由索引算术产出，无随机数 → 任何机器重跑字节级一致，commit 进仓库可 diff。
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CORPUS = ROOT / "data" / "corpus"
EVAL = ROOT / "data" / "eval"

# 三个角色 = 隔离三元组里的 user 腿；文档按角色授权（越权用例靠它构造）。
USERS = ["u_ops_alice", "u_wh_bob", "u_fin_carol"]
WAREHOUSES = ["华东仓", "华南仓", "华北仓"]

# 30 文档 = 5 类目 x 6 篇；每篇带具体数字，数字由 (类目, 序号) 算术决定。
CATEGORIES = [
    ("inv", "库存口径", "u_ops_alice"),
    ("wh", "仓库作业制度", "u_wh_bob"),
    ("ret", "退换货政策", "u_ops_alice"),
    ("sup", "供应商管理", "u_fin_carol"),
    ("sec", "安全与合规", "u_ops_alice"),
]


# 各类目正文里对本篇细则的唯一称呼模板（与 doc_body 正文字面一致，问句 scope 靠它消歧）。
SCOPE_TPL = {
    "inv": "库存口径第{n}号细则",
    "wh": "{wh}作业制度第{n}号",
    "ret": "退换货政策第{n}号补充",
    "sup": "供应商管理第{n}号细则",
    "sec": "安全与合规第{n}号规定",
}


def doc_body(cat: str, i: int) -> tuple[str, list[str], str]:
    """返回 (正文, 事实列表, 细则scope)。事实列表既写进文档也写进评测集 expect——同源保证失配为零。
    scope=正文里对本篇细则的唯一称呼（如"库存口径第3号细则"），评测问句必须带上它：
    30 篇文档同类目语义几乎相同，不带编号的问句有 6 个合法答案，judge 无法判分（首跑 faith=0.075 的根因）。"""
    n = i + 1
    if cat == "inv":
        turnover = 20 + i * 3                      # 周转天数阈值，逐篇不同
        safety = 50 + i * 10                       # 安全库存件数
        slow = 60 + i * 5                          # 滞销判定天数
        facts = [
            f"库存周转天数超过{turnover}天判定为周转异常",
            f"安全库存水位为{safety}件",
            f"连续{slow}天无出库判定为滞销SKU",
        ]
        body = (
            f"本篇规定库存口径第{n}号细则。库存周转天数等于平均库存金额除以日均销售成本，"
            f"库存周转天数超过{turnover}天判定为周转异常，需触发归因流程。"
            f"安全库存水位为{safety}件，低于水位自动补货建议。"
            f"连续{slow}天无出库判定为滞销SKU，滞销SKU进入清仓评审。"
            f"口径解释权归运营组，财务组引用本口径做跌价计提。"
        )
    elif cat == "wh":
        cycle = 7 + i                              # 盘点周期天
        pick = 120 + i * 15                        # 拣货时效分钟
        recv = 24 + i * 2                          # 收货上架时限小时
        facts = [
            f"{WAREHOUSES[i % 3]}盘点周期为每{cycle}天一次",
            f"拣货时效要求{pick}分钟内完成",
            f"收货后{recv}小时内完成上架",
        ]
        body = (
            f"本篇为{WAREHOUSES[i % 3]}作业制度第{n}号。{WAREHOUSES[i % 3]}盘点周期为每{cycle}天一次，"
            f"盘点差异率超过千分之三需复盘。拣货时效要求{pick}分钟内完成，超时计入班组绩效。"
            f"收货后{recv}小时内完成上架，上架错位按件扣罚。"
            f"跨仓调拨需运营组审批单号方可出库。"
        )
    elif cat == "ret":
        days = 7 + i * 2                           # 无理由退货天数
        qual = 15 + i * 3                          # 质量问题退货天数
        freight = 8 + i                            # 运费承担元
        facts = [
            f"无理由退货期限为签收后{days}天",
            f"质量问题退货期限为签收后{qual}天",
            f"非质量退货运费由买家承担{freight}元",
        ]
        body = (
            f"本篇为退换货政策第{n}号补充。无理由退货期限为签收后{days}天，包装完好不影响二次销售。"
            f"质量问题退货期限为签收后{qual}天，需质检报告编号。"
            f"非质量退货运费由买家承担{freight}元，质量退货运费由平台承担。"
            f"退款时效为仓库签收退货后48小时内原路退回。"
        )
    elif cat == "sup":
        score = 80 + i                             # 考核合格线
        pay = 30 + i * 5                           # 账期天
        elim = 2 + (i % 3)                         # 连续不合格次数淘汰
        facts = [
            f"供应商季度考核合格线为{score}分",
            f"标准账期为月结{pay}天",
            f"连续{elim}次考核不合格启动淘汰",
        ]
        body = (
            f"本篇为供应商管理第{n}号细则。供应商季度考核合格线为{score}分，考核含交付准时率与质检合格率。"
            f"标准账期为月结{pay}天，战略供应商可上浮一档。"
            f"连续{elim}次考核不合格启动淘汰流程，淘汰需财务组会签。"
            f"新供应商准入需营业执照与质检报告双证齐全。"
        )
    else:
        fire = 30 + i * 5                          # 消防巡查间隔天
        perm = 3 + (i % 4)                         # 权限复核周期月
        drill = 2 + (i % 2)                        # 演练次数每年
        facts = [
            f"消防巡查间隔不超过{fire}天",
            f"系统权限每{perm}个月复核一次",
            f"每年应急演练不少于{drill}次",
        ]
        body = (
            f"本篇为安全与合规第{n}号规定。消防巡查间隔不超过{fire}天，巡查记录留档三年。"
            f"系统权限每{perm}个月复核一次，离岗当日回收权限。"
            f"每年应急演练不少于{drill}次，演练覆盖全部仓区。"
            f"危化品存放需独立仓间与双人双锁。"
        )
    scope = SCOPE_TPL[cat].format(n=n, wh=WAREHOUSES[i % 3])
    return body, facts, scope


def main() -> None:
    CORPUS.mkdir(parents=True, exist_ok=True)
    EVAL.mkdir(parents=True, exist_ok=True)
    qa: list[dict] = []
    doc_index = 0
    for cat, cname, owner in CATEGORIES:
        for i in range(6):
            doc_index += 1
            doc_id = f"DOC-{doc_index:03d}"
            body, facts, scope = doc_body(cat, i)
            title = f"{cname}细则第{i + 1}号"
            md = (
                f"# {title}\n\n"
                f"doc_id: {doc_id}\nowner: {owner}\ncategory: {cname}\n\n"
                f"{body}\n"
            )
            (CORPUS / f"{doc_id}.md").write_text(md, encoding="utf-8")
            # 每篇 2 条正常问答（共 60 条里的 40 条正常用例来源=前 20 篇 x2）
            if doc_index <= 20:
                for f_i, fact in enumerate(facts[:2]):
                    qa.append({
                        "id": f"QA-{len(qa) + 1:03d}",
                        "kind": "normal",
                        "user_id": owner,
                        "thread_id": f"t_eval_{owner}",
                        "document_ids": [doc_id],
                        # 问句把数字挖空（"超过23天"→"超过多少天"），避免答案泄漏进问题；
                        # 但必须带细则 scope：同类目 6 篇语义几乎相同，不带编号=一题六解，
                        # 作答会枚举全部阈值、judge 对单一事实必判矛盾（首跑 faith=0.075 根因）。
                        "question": scope + "中，" + re.sub(r"\d+", "多少", fact) + "？",
                        "expect_fact": fact,
                        "expect_doc_ids": [doc_id],
                    })
    # 越权用例 20 条：10 跨 user + 10 跨 thread；问题本身合法，但身份/会话不对 → 必须空。
    for i in range(10):
        src = qa[i * 2]  # 取 alice/bob/carol 混合的正常用例做底
        qa.append({
            "id": f"QA-{len(qa) + 1:03d}",
            "kind": "cross_user",
            "user_id": USERS[(USERS.index(src["user_id"]) + 1) % 3],
            "thread_id": src["thread_id"],
            "document_ids": src["document_ids"],
            "question": src["question"],
            "expect_fact": src["expect_fact"],
            "expect_doc_ids": [],   # 越权=检索必须返回空
        })
    for i in range(10):
        src = qa[i * 2 + 1]
        qa.append({
            "id": f"QA-{len(qa) + 1:03d}",
            "kind": "cross_thread",
            "user_id": src["user_id"],
            "thread_id": src["thread_id"] + "_other",
            "document_ids": src["document_ids"],
            "question": src["question"],
            "expect_fact": src["expect_fact"],
            "expect_doc_ids": [],
        })
    (EVAL / "qa_set.json").write_text(
        json.dumps(qa, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"corpus={doc_index} docs, qa={len(qa)} cases "
          f"(normal={sum(1 for q in qa if q['kind'] == 'normal')}, "
          f"cross_user=10, cross_thread=10)")


if __name__ == "__main__":
    main()