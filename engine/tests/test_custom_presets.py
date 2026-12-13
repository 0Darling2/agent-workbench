"""app/custom_presets.py 单测（阶段 7 / G7，YAML 自定义 preset 加载器）。

覆盖加载器的全部拒绝路径（坏文件跳过而不是崩 engine）与两种合法用法（覆盖/新增+base 继承）。
"""
from __future__ import annotations

import textwrap

from app import custom_presets as cp


def _write(tmp_path, name: str, body: str):
    (tmp_path / name).write_text(textwrap.dedent(body), encoding="utf-8")


def _base_presets() -> dict:
    """伪造一份最小 PRESETS（只带加载器关心的键）。"""
    return {
        "audit": {
            "label": "只读审计", "description": "d", "tools": ["search_docs", "list_tickets"],
            "model_primary": "qwen-flash", "model_fallback": "qwen-plus",
            "skills": [], "memory": "audit", "allow_task": False, "allow_async": False,
            "budget": {"sum_tokens": 60000, "sum_messages": 40},
        },
    }


def test_new_preset_with_base(tmp_path, monkeypatch):
    monkeypatch.setattr(cp, "CUSTOM_DIR", tmp_path)
    _write(tmp_path, "lite.yaml", """
        name: audit_lite
        base: audit
        label: 轻量审计
        model_primary: qwen-plus
    """)
    presets = _base_presets()
    loaded = cp.apply_custom_presets(presets)
    assert loaded == ["audit_lite"]
    p = presets["audit_lite"]
    assert p["model_primary"] == "qwen-plus"          # 覆盖生效
    assert p["tools"] == ["search_docs", "list_tickets"]  # 未覆盖键继承 base
    assert p["_custom"] is True and p["_prompt_base"] == "audit"
    # 深拷贝：改自定义不污染 base
    assert presets["audit"]["model_primary"] == "qwen-flash"


def test_override_existing_preset(tmp_path, monkeypatch):
    """覆盖模式：name=已有 preset，不写 base 也合法（就地改配置）。"""
    monkeypatch.setattr(cp, "CUSTOM_DIR", tmp_path)
    _write(tmp_path, "ov.yaml", """
        name: audit
        description: 运营侧改过的描述
    """)
    presets = _base_presets()
    assert cp.apply_custom_presets(presets) == ["audit"]
    assert presets["audit"]["description"] == "运营侧改过的描述"
    assert presets["audit"]["label"] == "只读审计"   # 其余键不动


def test_budget_shallow_merge(tmp_path, monkeypatch):
    monkeypatch.setattr(cp, "CUSTOM_DIR", tmp_path)
    _write(tmp_path, "b.yaml", """
        name: audit_b
        base: audit
        budget:
          sum_tokens: 30000
    """)
    presets = _base_presets()
    cp.apply_custom_presets(presets)
    b = presets["audit_b"]["budget"]
    assert b["sum_tokens"] == 30000      # 写了的覆盖
    assert b["sum_messages"] == 40       # 没写的继承（浅合并）


def test_unknown_key_skips_file(tmp_path, monkeypatch):
    """多余键=手滑写错，整文件跳过（防静默失效）。"""
    monkeypatch.setattr(cp, "CUSTOM_DIR", tmp_path)
    _write(tmp_path, "bad.yaml", """
        name: x1
        base: audit
        model_primarry: typo-on-purpose
    """)
    presets = _base_presets()
    assert cp.apply_custom_presets(presets) == []
    assert "x1" not in presets


def test_unknown_tool_skips_file(tmp_path, monkeypatch):
    monkeypatch.setattr(cp, "CUSTOM_DIR", tmp_path)
    _write(tmp_path, "t.yaml", """
        name: x2
        base: audit
        tools: [search_docs, launch_missiles]
    """)
    presets = _base_presets()
    assert cp.apply_custom_presets(presets) == []
    assert "x2" not in presets


def test_missing_base_skips_file(tmp_path, monkeypatch):
    monkeypatch.setattr(cp, "CUSTOM_DIR", tmp_path)
    _write(tmp_path, "nb.yaml", """
        name: brand_new
        label: 没有 base 也没有同名 preset
    """)
    presets = _base_presets()
    assert cp.apply_custom_presets(presets) == []


def test_broken_yaml_skips_not_crash(tmp_path, monkeypatch):
    monkeypatch.setattr(cp, "CUSTOM_DIR", tmp_path)
    (tmp_path / "broken.yaml").write_text("name: [unclosed", encoding="utf-8")
    presets = _base_presets()
    assert cp.apply_custom_presets(presets) == []   # 语法错→跳过，不抛


def test_missing_dir_returns_empty(monkeypatch, tmp_path):
    monkeypatch.setattr(cp, "CUSTOM_DIR", tmp_path / "not-exist")
    assert cp.apply_custom_presets(_base_presets()) == []
