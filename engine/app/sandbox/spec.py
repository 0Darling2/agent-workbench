"""报告规格（spec）校验 · 阶段 6 / G6。

职责：把模型给的 JSON 规格校验成"可信数据"，再交给沙箱里的固定脚本渲染。
入参：模型产出的 dict（不可信）。出参：规范化后的 dict（字段齐全、长度受限）。
为什么必须有这一层：沙箱执行的是可信代码，但数据来自模型（可能被提示注入污染）。
  把攻击面从"代码"缩到"数据"的前提，就是数据有 schema 与体量上限——
  否则一个超大表格就能打爆磁盘/内存，隔离进程也白搭。
上限取值理由：报告是给人看的，8 个小节 / 200 行表格已远超真实需要；
  超限直接拒绝而不是静默截断，让模型知道要收敛（静默截断会产出"看起来对但缺数据"的报告）。
"""
from __future__ import annotations

# ---- 体量上限（逐条注释理由，改这里即改沙箱防护强度）----
MAX_TITLE = 120          # 标题过长会撑破 PDF 页眉
MAX_SUMMARY = 2000       # 摘要约一页纸
MAX_SECTIONS = 8         # 小节数：报告结构上限
MAX_HEADING = 80         # 小节标题
MAX_BODY = 3000          # 小节正文
MAX_COLUMNS = 10         # 表格列数：Excel/PDF 横向可读上限
MAX_ROWS = 200           # 表格行数：防止一次查询把全库塞进报告
MAX_CELL = 200           # 单元格长度：超长文本应放正文而非表格
MAX_FOOTER = 200         # 页脚（口径/参考日说明）

_ALLOWED_KINDS = ("xlsx", "pdf")


class SpecError(ValueError):
    """规格非法。为什么单独建异常：上层要把它转成模型可见的结构化错误，
    而不是当成沙箱崩溃（两者的处置完全不同：前者让模型改数据，后者要报系统故障）。"""


def _text(value, field: str, limit: int, required: bool = True) -> str:
    """取字符串字段并限长。入参 value/字段名/上限/是否必填；出参 str。
    非字符串直接拒绝（不做 str() 兜底）：静默转换会把 dict/list 变成 "{'a':1}" 这类垃圾文本进报告。"""
    if value is None or value == "":
        if required:
            raise SpecError(f"缺少必填字段 {field}")
        return ""
    if not isinstance(value, str):
        raise SpecError(f"{field} 必须是字符串，实际是 {type(value).__name__}")
    if len(value) > limit:
        raise SpecError(f"{field} 超长（{len(value)} > {limit} 字符），请收敛内容")
    return value


def _table(raw, where: str) -> dict | None:
    """校验表格。入参原始 table dict；出参 {"columns":[...], "rows":[[...]]} 或 None。
    单元格允许 str/int/float（数值是报告主体），其余类型拒绝；统一转成字符串渲染，
    但**保留原始数值给 Excel**（Excel 里数值应可参与计算，不能全存成文本）。"""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise SpecError(f"{where}.table 必须是对象")
    cols = raw.get("columns") or []
    rows = raw.get("rows") or []
    if not isinstance(cols, list) or not isinstance(rows, list):
        raise SpecError(f"{where}.table 的 columns/rows 必须是数组")
    if len(cols) > MAX_COLUMNS:
        raise SpecError(f"{where} 表格列数超限（{len(cols)} > {MAX_COLUMNS}）")
    if len(rows) > MAX_ROWS:
        raise SpecError(f"{where} 表格行数超限（{len(rows)} > {MAX_ROWS}）")
    columns = [_text(c, f"{where}.columns[{i}]", MAX_CELL) for i, c in enumerate(cols)]
    out_rows = []
    for ri, row in enumerate(rows):
        if not isinstance(row, list):
            raise SpecError(f"{where}.rows[{ri}] 必须是数组")
        if columns and len(row) != len(columns):
            raise SpecError(f"{where}.rows[{ri}] 列数与 columns 不一致（{len(row)} != {len(columns)}）")
        cells = []
        for ci, cell in enumerate(row):
            if isinstance(cell, bool) or not isinstance(cell, (str, int, float)):
                raise SpecError(f"{where}.rows[{ri}][{ci}] 只允许字符串或数值")
            if isinstance(cell, str) and len(cell) > MAX_CELL:
                raise SpecError(f"{where}.rows[{ri}][{ci}] 超长（> {MAX_CELL}）")
            cells.append(cell)
        out_rows.append(cells)
    return {"columns": columns, "rows": out_rows}


def validate_spec(raw: dict) -> dict:
    """校验并规范化报告规格。入参模型给的 dict；出参可直接写进沙箱的 spec dict。
    抛 SpecError 表示数据非法（模型应改数据重试），与沙箱执行失败严格区分。"""
    if not isinstance(raw, dict):
        raise SpecError("报告规格必须是 JSON 对象")
    sections_raw = raw.get("sections") or []
    if not isinstance(sections_raw, list):
        raise SpecError("sections 必须是数组")
    if len(sections_raw) > MAX_SECTIONS:
        raise SpecError(f"小节数超限（{len(sections_raw)} > {MAX_SECTIONS}）")
    sections = []
    for i, sec in enumerate(sections_raw):
        where = f"sections[{i}]"
        if not isinstance(sec, dict):
            raise SpecError(f"{where} 必须是对象")
        sections.append({
            "heading": _text(sec.get("heading"), f"{where}.heading", MAX_HEADING),
            "body": _text(sec.get("body"), f"{where}.body", MAX_BODY, required=False),
            "table": _table(sec.get("table"), where),
        })
    kinds = raw.get("kinds") or list(_ALLOWED_KINDS)
    if not isinstance(kinds, list) or not kinds:
        raise SpecError("kinds 必须是非空数组")
    for k in kinds:
        if k not in _ALLOWED_KINDS:
            raise SpecError(f"不支持的产物类型 {k}（只允许 {_ALLOWED_KINDS}）")
    # ---- 最低内容要求（G6 假PASS 修补：流水线全绿但报告是空壳）----
    # 为什么加：首版只校验"格式合法+体量不超"，结果模型给了只有标题的 spec，
    #   生成/校验/审批/下载全过，用户拿到的却是一份空报告。
    #   "过校验"必须意味着"是份能用的交付物"，而不只是"文件头对得上"。
    if not sections:
        raise SpecError("报告至少要有一个小节（只有标题的空报告不是交付物）")
    if "xlsx" in kinds and not any(s["table"] and s["table"]["rows"] for s in sections):
        raise SpecError("Excel 报告至少要有一张带数据行的表格（数值须来自取数工具，不能凭空写）")
    return {
        "title": _text(raw.get("title"), "title", MAX_TITLE),
        "as_of": _text(raw.get("as_of"), "as_of", 32, required=False),
        "summary": _text(raw.get("summary"), "summary", MAX_SUMMARY, required=False),
        "footer": _text(raw.get("footer"), "footer", MAX_FOOTER, required=False),
        "sections": sections,
        "kinds": kinds,
    }