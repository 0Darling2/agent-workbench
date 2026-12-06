"""skills 包与渐进披露（阶段 5 步骤7 / G5，教材 SkillsMiddleware 的纯 langchain 等价实现）。

职责：
  - 披露：每次模型调用前，只把本 preset 启用的技能包 **name + description** 注入 system prompt。
  - 按需读：read_skill(name) 工具读该技能包正文（流程/口径/模板），同一任务只读一次（prompt 约束）。
为什么渐进披露（教材同款）：技能正文动辄上千字，全部常驻会白吃上下文预算；
  先给"目录"（名字+一句话用途），模型判断需要哪本再翻正文——这就是 progressive disclosure。
为什么自研而不用 deepagents.SkillsMiddleware：用户裁决①纯 langchain 自研（不引 deepagents），
  机制照教材、代码自己写，每层可解释（AGENTS.md 红线：切换是配置级，不收用户上传代码）。
只读：不提供写 skills 的工具（等价教材的 write deny）——技能包是仓库里的受控资产，改它走 git 评审。
preset → skills 映射在 presets.py（ops-analysis / deep-research / audit-report），本模块只负责读与披露。
"""
from __future__ import annotations

from pathlib import Path

from langchain.agents.middleware import dynamic_prompt
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from app.presets import get_preset

# engine/skills/<name>/SKILL.md（parents: middleware → app → engine）
SKILLS_DIR = Path(__file__).resolve().parents[2] / "skills"
_BODY_CAP = 6000      # 单次读正文上限（字符）：防一本技能书把上下文吃满


def _parse_frontmatter(text: str) -> tuple[dict, str]:
    """极简 frontmatter 解析：--- 包裹的 name/description 键值 + 正文。

    为什么不用 yaml 库：技能头只有两个固定键，手写解析零依赖、行为可预测（教材也是 name+description）。
    """
    meta: dict = {}
    body = text
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            for line in parts[1].splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip()] = v.strip()
            body = parts[2].lstrip("\n")
    return meta, body


def skill_meta(name: str) -> dict | None:
    """读技能包的 name/description（披露用）；不存在返回 None。"""
    path = SKILLS_DIR / name / "SKILL.md"
    if not path.is_file():
        return None
    meta, _ = _parse_frontmatter(path.read_text(encoding="utf-8"))
    return {"name": meta.get("name", name), "description": meta.get("description", "")}


def make_skills_middleware(preset_name: str):
    """按 preset 造披露中间件：只注入目录（name+description），不注入正文。"""
    cfg = get_preset(preset_name)
    names = cfg.get("skills") or []

    @dynamic_prompt
    def disclose(request) -> str:
        base = request.system_message
        base_text = getattr(base, "content", base) or ""
        if not isinstance(base_text, str):
            base_text = str(base_text)
        entries = [m for m in (skill_meta(n) for n in names) if m]
        if not entries:
            return base_text
        listing = "\n".join(f"- {m['name']}：{m['description']}" for m in entries)
        return (
            base_text
            + "\n\n<available_skills>\n"
            + "本模式启用的技能包（只列目录，正文按需读）：\n"
            + listing
            + "\n需要具体流程/口径/报告模板时，调 read_skill(name) 读正文；"
            + "同一任务同一本只读一次，不要反复读。未列出的技能包本模式不可用。\n"
            + "</available_skills>"
        )

    return disclose


@tool
def read_skill(name: str, config: RunnableConfig) -> str:
    """读取一个技能包的正文（流程/口径/模板）。name 必须是 <available_skills> 里列出的名字。

    为什么按需读：技能正文较长，常驻会挤占上下文；先看目录再翻需要的那本（渐进披露）。
    同一任务同一本只读一次；本模式未启用的技能包读不到（preset 级隔离）。
    """
    conf = dict((config or {}).get("configurable") or {})
    preset = conf.get("preset", "opsintel")
    allowed = get_preset(preset).get("skills") or []
    if name not in allowed:
        return f"本模式（{preset}）未启用技能包 {name}；可用：{allowed}。不要猜测未启用技能的内容。"
    path = SKILLS_DIR / name / "SKILL.md"
    if not path.is_file():
        return f"技能包 {name} 不存在（仓库里没有 engine/skills/{name}/SKILL.md）。"
    _, body = _parse_frontmatter(path.read_text(encoding="utf-8"))
    if len(body) > _BODY_CAP:
        body = body[:_BODY_CAP] + "\n…[正文超长已截断，如需其余部分请说明具体小节]"
    return f"技能包 {name} 正文：\n{body}"


__all__ = ["make_skills_middleware", "read_skill", "skill_meta", "SKILLS_DIR"]
