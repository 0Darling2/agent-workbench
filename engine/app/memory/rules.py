"""常驻规则记忆（阶段5 步骤5 / G5 断言2、3）。

职责：
  - 读：每次模型调用前，把当前 (user_id, preset) 的常驻规则注入 system prompt 的 <agent_memory> 段。
  - 写：save_rule 把用户确认的规则落库（L1 通知级，不需人工审批）；list_rules 供演示/核查。

存储底座（用户裁决 m04629 选 B）：**engine 自己的 PG 库 opsintel_engine.agent_rules 表**。
  为什么不用 LangGraph Store：实测公开 dev 服务器是 inmem runtime——checkpoint/threads 会刷盘到
  .langgraph_api（重启可恢复），但 **Store 是纯内存不刷盘**，重启后 SDK 查 Store 返回 None，
  记忆丢失（G5 首跑还因"模型举例提到规则"造成假 PASS）。规则要跨重启长期存活，必须落真持久层。
  为什么落 engine 库而不是 platform 库：数据归属红线——engine 库=checkpoint+记忆，platform 库=业务/注册/评测/计费。
  为什么用独立环境变量 RULES_DATABASE_URI：dev 运行时可能覆写 DATABASE_URI（曾实测被改成 ":memory:"），
  自己的记忆连接不能受它影响。

隔离：主键 (user_id, preset) —— **preset 进主键**是 G5 断言3"记忆不串"的关键：
  运营分析存的规则，只读审计读不到；切换 agent 不会带错上下文（与原 Store 命名空间语义等价）。
为什么用 dynamic_prompt 而不是 before_agent 追加 SystemMessage：后者每轮往历史堆一条，
  越积越多还会被摘要吃掉；dynamic_prompt 每次调用**重算** system prompt，零累积、不占消息预算。
容错：读失败 → 跳过注入（fail-open，记忆故障不阻塞回答）；写失败 → 如实告知未记住（fail-loud）。
优先级：系统与安全规则 > 本轮用户明确要求 > agent_memory（注入文案写明，防记忆覆盖安全约束）。
上限 1500 字符（教材同款）：超限按行截断保留最新，不引压缩模型链（MVP 取舍）。
"""
from __future__ import annotations

import os

import psycopg
from langchain.agents.middleware import dynamic_prompt
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

MEMORY_CAP = 1500          # 常驻规则上限（字符），照教材 agent_memory 上限
TABLE = "agent_rules"      # engine 库里的记忆表（迁移 infra/migrations/V7__agent_rules_engine.sql）


def _uri() -> str:
    """记忆库连接串：优先专用 RULES_DATABASE_URI；DATABASE_URI 仅在确实是 PG 串时兜底。"""
    uri = os.environ.get("RULES_DATABASE_URI", "")
    if uri.startswith("postgres"):
        return uri
    fallback = os.environ.get("DATABASE_URI", "")
    return fallback if fallback.startswith("postgres") else ""


def _identity(config: RunnableConfig | None) -> tuple[str, str]:
    """从 configurable 取身份与 preset（platform 注入，模型不得自报——E4 认证注入同一条链）。"""
    conf = dict((config or {}).get("configurable") or {})
    return conf.get("user_id", "u_ops_alice"), conf.get("preset", "opsintel")


def _read_rules(user_id: str, preset: str) -> str:
    """读常驻规则文本；任何异常返回空串（fail-open：记忆故障不阻塞主流程）。"""
    uri = _uri()
    if not uri:
        return ""
    try:
        with psycopg.connect(uri, connect_timeout=3) as conn, conn.cursor() as cur:
            cur.execute(f"SELECT content FROM {TABLE} WHERE user_id=%s AND preset=%s",
                        (user_id, preset))
            row = cur.fetchone()
            return (row[0] or "")[:MEMORY_CAP] if row else ""
    except Exception:  # noqa: BLE001 — 教材原则：召回失败不阻塞回答
        return ""


def _write_rules(user_id: str, preset: str, content: str) -> None:
    """UPSERT 整份规则文本（一个 (user,preset) 一行）；失败向上抛，由 save_rule 如实告知。"""
    uri = _uri()
    if not uri:
        raise RuntimeError("未配置 RULES_DATABASE_URI（engine 记忆库连接串）")
    with psycopg.connect(uri, connect_timeout=3, autocommit=True) as conn, conn.cursor() as cur:
        # ON CONFLICT 原子覆盖：并发写同一 (user,preset) 不会插出两行（主键兜底）
        cur.execute(
            f"INSERT INTO {TABLE} (user_id, preset, content) VALUES (%s,%s,%s) "
            "ON CONFLICT (user_id, preset) DO UPDATE "
            "SET content=EXCLUDED.content, updated_at=now()",
            (user_id, preset, content),
        )


def make_memory_middleware(preset_name: str):
    """按 preset 造记忆注入中间件（dynamic_prompt：每次模型调用重算 system prompt）。

    入参 preset_name：命名空间末段兜底（正常由 platform 传来的 configurable.preset 决定）。
    出参：AgentMiddleware，插在 model_resilience 之后（先定模型，再定 prompt）。
    """

    @dynamic_prompt
    def inject_memory(request) -> str:
        base = request.system_message
        base_text = getattr(base, "content", base) or ""
        if not isinstance(base_text, str):
            base_text = str(base_text)
        conf = getattr(getattr(request, "runtime", None), "context", None) or {}
        user_id = conf.get("user_id", "u_ops_alice") if isinstance(conf, dict) else "u_ops_alice"
        preset = conf.get("preset", preset_name) if isinstance(conf, dict) else preset_name
        rules = _read_rules(user_id, preset)
        if not rules:
            return base_text
        return (
            base_text
            + "\n\n<agent_memory>\n"
            + "以下是该用户在本助手模式下确认过的常驻规则（跨会话记忆）。"
            + "优先级：系统与安全规则 > 本轮用户明确要求 > 本段记忆；冲突时按此顺序取舍。\n"
            + rules
            + "\n</agent_memory>"
        )

    return inject_memory


def _truncate_by_lines(text: str, cap: int = MEMORY_CAP) -> tuple[str, bool]:
    """超限按行截断：保留靠后的行（最新规则优先），返回 (文本, 是否截断)。

    为什么按行而非硬切字符：规则一行一条，硬切会把最后一条切成半句，模型可能误读。
    """
    if len(text) <= cap:
        return text, False
    kept: list[str] = []
    total = 0
    for line in reversed(text.splitlines()):   # 从最新往回装，装满即停
        if total + len(line) + 1 > cap:
            break
        kept.append(line)
        total += len(line) + 1
    return "\n".join(reversed(kept)), True


def _merge(existing: str, new: str) -> str:
    """合并去重：同一句规则重复保存只留一条（保序，先旧后新）。"""
    seen: set[str] = set()
    lines: list[str] = []
    for line in (existing + "\n" + new).splitlines():
        s = line.strip()
        if s and s not in seen:
            seen.add(s)
            lines.append(s)
    return "\n".join(lines)


@tool
def save_rule(content: str, config: RunnableConfig) -> str:
    """把一条用户确认的常驻规则写入长期记忆（跨会话、跨重启生效，L1 通知级、无需人工审批）。

    content：规则正文，一行一条（如"周转天数超过 30 天即视为滞销，需提示风险"）。
    只在用户明确要求"记住/以后都按这个口径"时调用；不要把临时问答当规则存。
    写入后在本助手模式的后续所有会话里生效（同一用户同一 preset），切换 preset 不共享。
    """
    if not content or not content.strip():
        return "规则内容为空，未写入。请给出要记住的具体规则。"
    user_id, preset = _identity(config)
    merged = _merge(_read_rules(user_id, preset), content.strip())
    merged, truncated = _truncate_by_lines(merged)
    try:
        _write_rules(user_id, preset, merged)
    except Exception as exc:  # noqa: BLE001 — 写失败要如实告知，不能假装记住了
        return f"记忆写入失败（{type(exc).__name__}）：{exc}。请如实告知用户本次未记住。"
    note = "（超过 1500 字符上限，已按行保留最新规则）" if truncated else ""
    return (f"已记住（L1 通知，无需审批）：当前 {preset} 模式常驻规则 {len(merged)} 字符{note}。"
            "后续本模式的所有会话都会遵循；切换 preset 不共享这份记忆。")


@tool
def list_rules(config: RunnableConfig) -> str:
    """列出当前用户在本助手模式下的常驻规则（长期记忆）全文，供核查与演示。"""
    user_id, preset = _identity(config)
    text = _read_rules(user_id, preset)
    if not text:
        return f"当前 {preset} 模式没有常驻规则（记忆为空）。"
    return f"当前 {preset} 模式常驻规则（{len(text)} 字符）：\n{text}"


__all__ = ["make_memory_middleware", "save_rule", "list_rules", "MEMORY_CAP", "TABLE"]
