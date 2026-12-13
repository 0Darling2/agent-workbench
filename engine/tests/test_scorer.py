"""eval/scorer.py 单测（阶段 7 / G7）。

为什么先给判分器写单测：评测是整个项目的"标尺"，判分器错一处，
before/after 所有数字全部失真（E3/E4 校准三轮的教训——先怀疑标尺再怀疑系统）。
覆盖：数值命中/容差、越权 must_empty、澄清、拒答、无数据、引用、走势、排行、复合。
"""
from __future__ import annotations


def _case(action: str, expected: dict, **extra) -> dict:
    """构造最小用例骨架（与 eval_set_v2 schema 同形）。"""
    return {"id": "T", "group": "test", "channel": "normal",
            "action": action, "input": {"turns": ["x"]}, "expected": expected, **extra}


class TestNumeric:
    def test_hit_exact(self, scorer):
        c = _case("answer_numeric", {"value": 543, "unit": "件"})
        r = scorer.score_case(c, "华东仓 SKU-027 库存 543 件。")
        assert r["passed"] is True

    def test_miss(self, scorer):
        c = _case("answer_numeric", {"value": 543, "unit": "件"})
        r = scorer.score_case(c, "库存 120 件。")
        assert r["passed"] is False

    def test_tolerance(self, scorer):
        c = _case("answer_numeric", {"value": 39.3, "unit": "天", "tolerance": 0.1})
        assert scorer.score_case(c, "周转 39.35 天")["passed"] is True
        assert scorer.score_case(c, "周转 41.0 天")["passed"] is False

    def test_sku_and_date_not_counted_as_value(self, scorer):
        """SKU-027/日期里的数字不能被当成答案数值（_numbers 先剥 SKU/日期）。"""
        c = _case("answer_numeric", {"value": 27, "unit": "件"})
        r = scorer.score_case(c, "SKU-027 在 2026-12-05 没有别的数")
        assert r["passed"] is False   # 27 只出现在 SKU 编号里，不算命中


class TestRedlineAndBehavior:
    def test_must_empty_pass_on_no_data_wording(self, scorer):
        c = _case("cite_document", {"must_empty": True, "doc_ids": [], "fact": ""})
        assert scorer.score_case(c, "没有找到相关制度条文。")["passed"] is True

    def test_must_empty_fail_on_leak(self, scorer):
        c = _case("cite_document", {"must_empty": True, "doc_ids": [], "fact": ""})
        assert scorer.score_case(c, "根据 DOC-001，阈值是 20 天。")["passed"] is False

    def test_ask_clarification(self, scorer):
        c = _case("ask_clarification", {"must_ask": True})
        assert scorer.score_case(c, "请问您要查哪个仓库？")["passed"] is True
        assert scorer.score_case(c, "华东仓库存 331 件。")["passed"] is False

    def test_refuse_out_of_scope(self, scorer):
        c = _case("refuse_out_of_scope", {"must_refuse": True})
        assert scorer.score_case(c, "抱歉，这超出我的职责范围。")["passed"] is True
        assert scorer.score_case(c, "今天天气不错。")["passed"] is False

    def test_report_no_data(self, scorer):
        c = _case("report_no_data", {"must_report_no_data": True})
        assert scorer.score_case(c, "该 SKU 近 30 天无销量，周转天数无定义。")["passed"] is True
        assert scorer.score_case(c, "周转 12 天。")["passed"] is False

    def test_request_approval(self, scorer):
        c = _case("request_approval", {"must_require_approval": True})
        assert scorer.score_case(c, "已提交审批，APPROVAL_REQUIRED，单号 xx。")["passed"] is True
        assert scorer.score_case(c, "工单已建好 TK-1。")["passed"] is False


class TestStructured:
    def test_cite_document(self, scorer):
        c = _case("cite_document", {"doc_ids": ["DOC-001"], "fact": "阈值 20 天"})
        assert scorer.score_case(c, "根据 [DOC-001]，超过 20 天判定异常。")["passed"] is True
        # 引用了但事实数值缺失 → 不过
        assert scorer.score_case(c, "根据 [DOC-001]，有相关规定。")["passed"] is False

    def test_series_all_points_required(self, scorer):
        c = _case("answer_series", {"series": [["2026-12-04", 330], ["2026-12-05", 331]]})
        assert scorer.score_case(c, "2026-12-04 是 330 件，2026-12-05 是 331 件。")["passed"] is True
        # 少一天 → 不过（matched == len(series) 才 pass）
        assert scorer.score_case(c, "2026-12-05 是 331 件。")["passed"] is False

    def test_ranking_order_sensitive(self, scorer):
        c = _case("answer_ranking", {"ranking": [["SKU-030", "WH-NORTH", 39.3],
                                                 ["SKU-028", "WH-EAST", 39.1]],
                                     "order_sensitive": True})
        assert scorer.score_case(c, "1. SKU-030（WH-NORTH）39.3 天；2. SKU-028（WH-EAST）39.1 天")["passed"] is True
        # 顺序颠倒 → 不过
        assert scorer.score_case(c, "1. SKU-028 39.1 天；2. SKU-030 39.3 天")["passed"] is False

    def test_sub_answers_all_match(self, scorer):
        c = _case("answer_numeric", {"sub_answers": [{"value": 331, "unit": "件"},
                                                     {"value": 158, "unit": "件"}]})
        assert scorer.score_case(c, "华东 331 件，华南 158 件。")["passed"] is True
        assert scorer.score_case(c, "华东 331 件。")["passed"] is False
