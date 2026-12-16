"""pytest 共享配置（阶段 7 / G7 tests 补齐）。

路径约定：
- engine 包（app.*）：测试从 engine/ 目录跑（uv run pytest），engine 本身在 sys.path。
- eval/scorer.py 与 app/rag/chunking.py 用 importlib 按文件加载：
  它们的包 __init__ 有重副作用（app.rag 会建 Chroma 客户端），单测不该拖起整个存储层。
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]   # agent-workbench/
ENGINE_ROOT = REPO_ROOT / "engine"


def load_module_from_file(name: str, path: Path):
    """按文件路径加载模块，绕开包 __init__ 的副作用（Chroma/psycopg 连接等）。"""
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="session")
def scorer():
    """eval/scorer.py（纯文本判分器，无外部依赖）。"""
    return load_module_from_file("_scorer_under_test", REPO_ROOT / "eval" / "scorer.py")


@pytest.fixture(scope="session")
def chunking():
    """app/rag/chunking.py（切片器，纯函数）。"""
    return load_module_from_file("_chunking_under_test", ENGINE_ROOT / "app" / "rag" / "chunking.py")


@pytest.fixture(scope="session")
def extract():
    """app/rag/extract.py（阶段 8 文档解析器，纯函数 + 惰性三方导入，无 app 包依赖）。"""
    return load_module_from_file("_extract_under_test", ENGINE_ROOT / "app" / "rag" / "extract.py")


@pytest.fixture(scope="session")
def sandbox_runner():
    """app/sandbox/runner.py（沙箱执行器，纯标准库模块级——ctypes/openpyxl 都是惰性导入）。"""
    return load_module_from_file("_sandbox_runner_under_test",
                                 ENGINE_ROOT / "app" / "sandbox" / "runner.py")


@pytest.fixture(scope="session")
def build_report():
    """app/sandbox/build_report.py（沙箱内固定生成器；openpyxl/reportlab 在函数内惰性导入，
    模块加载本身零副作用——它本来就是"被执行的脚本"不是"被 import 的包成员"）。"""
    return load_module_from_file("_build_report_under_test",
                                 ENGINE_ROOT / "app" / "sandbox" / "build_report.py")
