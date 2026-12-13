"""自定义 YAML preset 加载（阶段 7 / G7，路线 md:94 "registry 深化：自定义 YAML preset"）。

职责：启动时扫描 engine/presets_custom/*.yaml，把用户自定义 preset 合并进 PRESETS 表。
两种用法：
1. 覆盖已有 preset：YAML 里 name 写已存在的名字（如 audit），给出的键覆盖原值——
   改模型档位/加减工具不用碰 Python 代码。
2. 新增 preset：name 写新名字 + base 写继承源（深拷贝后覆盖）。
   **边界（如实声明）**：新名字要能被会话调用，还需在 langgraph.json 的 graphs 里加一行
   "<name>": "./app/agent_factory.py:<name>" 并重启 engine——公开 dev 的 graph 注册表是静态的，
   热注册属部署形态（LangGraph Platform）能力，本机不假装支持。

为什么坏文件跳过而不是让整个 engine 起不来（fail-open at load）：
  自定义 preset 是"运营配置"，一份写坏的 YAML 不应该拖死四个标准 graph；
  跳过时打 WARNING 日志（fail-loud in log），build_agent 里还有 KeyError 兜底（缺工具早失败）。
"""
from __future__ import annotations

import copy
import logging
import os
from pathlib import Path

import yaml

logger = logging.getLogger(__name__)

# presets_custom/ 目录：与 engine 包同级，放运营侧 YAML（不进 app 包，配置与代码分离）
CUSTOM_DIR = Path(os.environ.get("CUSTOM_PRESET_DIR",
                                 Path(__file__).resolve().parents[1] / "presets_custom"))

# 装配目录里合法的工具名（镜像 agent_factory._tool_catalog 的键；此处静态列出避免循环导入，
# build_agent 装配时的 KeyError 仍是最终兜底——两处漂移会在那时暴露而不是静默）
KNOWN_TOOLS = {
    "search_docs", "query_value", "query_trend", "query_rank", "query_share",
    "query_compare", "query_default", "query_turnover",
    "create_ticket", "get_ticket", "list_tickets",
    "task", "start_async_research", "check_async_task",
    "save_rule", "list_rules", "read_large_result", "read_skill", "replan",
    "build_report", "publish_artifact",
}

# preset 合法键（与 presets.py PRESETS 条目同构；多出未知键视为写错，跳过该文件）
KNOWN_KEYS = {
    "name", "base", "label", "description", "tools", "model_primary", "model_fallback",
    "skills", "memory", "allow_task", "allow_async", "budget", "background",
}


def _load_one(path: Path, presets: dict) -> str | None:
    """加载单个 YAML；成功返回 preset 名，失败返回 None（原因进日志）。"""
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception as exc:  # YAML 语法错/读不了
        logger.warning("自定义 preset %s 解析失败，跳过：%s", path.name, exc)
        return None
    if not isinstance(raw, dict) or "name" not in raw:
        logger.warning("自定义 preset %s 缺 name 字段，跳过", path.name)
        return None
    name = str(raw["name"])
    unknown = set(raw) - KNOWN_KEYS
    if unknown:
        logger.warning("自定义 preset %s 有未知键 %s（防手滑写错静默失效），跳过", name, unknown)
        return None

    # base 继承：深拷贝已有 preset 再覆盖；没写 base 时，覆盖模式要求 name 已存在，新增模式必须给 base
    base_name = raw.get("base") or (name if name in presets else None)
    if base_name and base_name in presets:
        cfg = copy.deepcopy(presets[base_name])
        cfg["_prompt_base"] = base_name   # 行为提示词继承 base（PROMPTS 表没有自定义名字）
    elif base_name:
        logger.warning("自定义 preset %s 的 base=%s 不存在，跳过", name, base_name)
        return None
    else:
        logger.warning("自定义 preset %s 是新名字但没写 base（无继承源），跳过", name)
        return None

    # 逐键覆盖（只认 KNOWN_KEYS 里除 name/base 的键）
    for key in KNOWN_KEYS - {"name", "base"}:
        if key in raw:
            value = raw[key]
            if key == "budget" and isinstance(cfg.get("budget"), dict) and isinstance(value, dict):
                cfg["budget"] = {**cfg["budget"], **value}   # 预算做浅合并：只写想改的阈值
            else:
                cfg[key] = value

    # 工具名合法性校验（缺一个都拒绝：错名字会让装配期才炸，提前到加载期给出可读信息）
    bad_tools = [t for t in cfg.get("tools", []) if t not in KNOWN_TOOLS]
    if bad_tools:
        logger.warning("自定义 preset %s 引用了未登记工具 %s，跳过", name, bad_tools)
        return None

    cfg["_custom"] = True          # 描述接口用它标"自定义"（管理端 preset 卡片可见）
    cfg["_custom_file"] = path.name
    presets[name] = cfg
    logger.info("自定义 preset 已加载：%s ← %s（base=%s）", name, path.name, base_name)
    return name


def apply_custom_presets(presets: dict) -> list[str]:
    """扫描目录逐个加载；返回成功加载的名字列表。目录不存在=没配自定义，静默返回空。"""
    if not CUSTOM_DIR.is_dir():
        return []
    loaded: list[str] = []
    for path in sorted(CUSTOM_DIR.glob("*.yaml")) + sorted(CUSTOM_DIR.glob("*.yml")):
        name = _load_one(path, presets)
        if name:
            loaded.append(name)
    return loaded
