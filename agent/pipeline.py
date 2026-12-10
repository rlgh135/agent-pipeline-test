"""방식 B — 코드 파이프라인: 단계 순서는 코드가 정하고, 모델은 판단이 필요한 노드에서만 부른다.

  질문 ─ 되묻기(코드) ─ 범위 밖(코드) ─ 최신일(코드) ─ 라우터(LLM, JSON) ─ 기간 계산(코드)
       ─ SQL 노드(LLM + 도구 루프) ─ 충분성(LLM, JSON) ─┬─ 부족 → 추가 조회(최대 1~2회)
       ─ 답 작성(LLM) ─ 숫자 대조(코드, 기록만) ─ 후속 질문(LLM, JSON)

PIPELINE_VARIANT(b1 | b2, 기본 b2)로 SQL · 충분성 노드에 주는 지식을 바꾼다(prompts.py).
노드 = 함수, 상태 = State 하나로 둬서 LangGraph 같은 그래프 프레임워크로 옮기기 쉽게 했다.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field

from . import db, llm, prompts, rules, tools

OOS = "죄송합니다. 요청하신 내용은 현재 답변하기 어려운 질문입니다."      # b2 그대로(이유 없음) — 블로그 6편의 약점
CLARIFY = "조회할 기간이나 비교 기준을 조금 더 구체적으로 알려 주세요."


def variant() -> str:
    return os.environ.get("PIPELINE_VARIANT", "b2")


# ---------------------------------------------------------------- JSON 스키마 (structured outputs)
_S, _I = {"type": "string"}, {"type": "integer"}


def _obj(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


ROUTER_SCHEMA = _obj({
    "route": {"type": "string", "enum": ["query", "definition", "out_of_scope", "clarify"]},
    "answer_type": {"type": "string", "enum": ["single", "kpi_compare", "analysis", "none"]},
    "period": _obj({"base": {"type": "string", "enum": rules.PERIOD_BASES},
                    "compare": {"type": "string", "enum": rules.COMPARES},
                    "n": _I, "year": _I, "quarter": _I, "half": _I,
                    "from_month": _S, "to_month": _S, "from": _S, "to": _S, "compare_from": _S, "compare_to": _S}),
    "query": _S,
    "reason": _S,
})
SUFF_SCHEMA = _obj({"ok": {"type": "boolean"}, "follow_up": _S})
RELATED_SCHEMA = _obj({"questions": {"type": "array", "items": _S}})
SQL_TOOLS = tools.api_tools(["run_sql", "distinct_values"])


@dataclass
class State:
    question: str
    today: str = ""
    latest: str = ""
    route: dict = field(default_factory=dict)
    period: dict = field(default_factory=dict)
    queries: list = field(default_factory=list)     # [{question, sqls, tables, note}]
    answer: str = ""
    related: list = field(default_factory=list)
    lint: dict = field(default_factory=dict)
    steps: list = field(default_factory=list)       # 노드별 기록 (디버깅용)
    exit: str = ""                                  # 조회 없이 끝난 이유


def _step(s: State, node: str, t0: float, **kw) -> None:
    s.steps.append({"node": node, "seconds": round(time.time() - t0, 2), **kw})


def _json_call(usage, node, system, user, schema, effort="low") -> dict:
    r = llm.create(usage, node, system=llm.system_block(system), messages=[{"role": "user", "content": user}],
                   output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}})
    return json.loads(llm.text_of(r))


# ---------------------------------------------------------------- 노드
def node_router(s: State, usage) -> None:
    t0 = time.time()
    user = f"[오늘] {s.today}\n[데이터 최신일] {s.latest}\n[사용자 질문] {s.question}"
    s.route = _json_call(usage, "router", prompts.router(), user, ROUTER_SCHEMA)
    _step(s, "router(llm)", t0, route=s.route["route"], answer_type=s.route["answer_type"], query=s.route["query"])


def node_period(s: State) -> None:
    t0 = time.time()
    p = {k: v for k, v in s.route["period"].items() if v not in (0, "")}   # 빈칸(0, "") 은 '말하지 않음'
    s.period = rules.resolve_period(p, tools.today(), tools.latest())
    _step(s, "period(code)", t0, period=s.period)


def node_sql(question: str, usage, max_calls: int = 8) -> dict:
    """조회 담당: 틀을 골라 SQL을 만들고 실행한다. 오류 수정 · 값 확인을 위해 작은 도구 루프를 둔다."""
    t0 = time.time()
    sess = tools.Session()
    msgs = [{"role": "user", "content": question}]
    note = ""
    for _ in range(max_calls + 1):
        r = llm.create(usage, "sql", system=llm.system_block(prompts.sql(variant())), tools=SQL_TOOLS,
                       messages=msgs, cache_control={"type": "ephemeral"}, output_config={"effort": "medium"})
        msgs.append({"role": "assistant", "content": r.content})
        calls = [b for b in r.content if b.type == "tool_use"]
        if r.stop_reason != "tool_use" or not calls:
            note = llm.text_of(r)
            break
        results = []
        for b in calls:
            out, err = sess.call(b.name, b.input or {})
            results.append({"type": "tool_result", "tool_use_id": b.id, "content": out, "is_error": err})
        msgs.append({"role": "user", "content": results})
    return {"question": question, "sqls": [t["sql"] for t in sess.tables], "tables": sess.tables,
            "note": note, "seconds": round(time.time() - t0, 1)}


def node_query(s: State, usage, q: str, node: str) -> None:
    t0 = time.time()
    ask = q
    if variant() == "b2":   # b2: 조회 질문만이 아니라 원 질문 · 답변 유형도 준다
        ask = f"[사용자 원 질문] {s.question}\n[답변 유형] {s.route['answer_type']}\n[이번 조회 질문] {q}"
    res = node_sql(ask, usage)
    res["question"] = q
    s.queries.append(res)
    _step(s, node, t0, question=q, sql_count=len(res["sqls"]))


def _tables_text(s: State) -> str:
    parts = []
    for i, q in enumerate(s.queries, 1):
        parts.append(f"### 조회 {i}: {q['question']}")
        for t in q["tables"]:
            parts.append(f"SQL:\n{t['sql']}\n표: {db.dumps({'columns': t['columns'], 'rows': t['rows']})}")
        if not q["tables"]:
            parts.append("(조회 결과 없음)")
    return "\n\n".join(parts)


def node_sufficiency(s: State, usage) -> dict:
    t0 = time.time()
    user = f"[답변 유형] {s.route['answer_type']}\n[사용자 질문] {s.question}\n\n[조회한 질문과 표]\n{_tables_text(s)}"
    out = _json_call(usage, "sufficiency", prompts.sufficiency(s.route["answer_type"], variant()), user, SUFF_SCHEMA)
    _step(s, "sufficiency(llm)", t0, ok=out["ok"], follow_up=out["follow_up"])
    return out


def node_answer(s: State, usage) -> None:
    t0 = time.time()
    user = (f"[오늘] {s.today}\n[답변 유형] {s.route['answer_type']}\n[사용자 질문] {s.question}\n"
            f"[조회 기간] {s.period.get('suffix', '')}\n[데이터 최신일] {s.latest}\n\n[조회 결과]\n{_tables_text(s)}")
    r = llm.create(usage, "answer", system=llm.system_block(prompts.answer()),
                   messages=[{"role": "user", "content": user}], output_config={"effort": "medium"})
    s.answer = llm.text_of(r)
    _step(s, "answer(llm)", t0, chars=len(s.answer))


def node_lint(s: State) -> None:
    t0 = time.time()
    s.lint = rules.lint(s.answer, [t for q in s.queries for t in q["tables"]])
    _step(s, "lint(code)", t0, warnings=len(s.lint["warnings"]))


def node_related(s: State, usage) -> None:
    t0 = time.time()
    user = f"[사용자 질문] {s.question}\n\n[답변]\n{s.answer}"
    s.related = _json_call(usage, "related", prompts.related(), user, RELATED_SCHEMA)["questions"][:3]
    _step(s, "related(llm)", t0)


def node_definition(s: State, usage) -> None:
    t0 = time.time()
    r = llm.create(usage, "definition", system=llm.system_block(prompts.definition()),
                   messages=[{"role": "user", "content": s.question}], output_config={"effort": "low"})
    s.answer = llm.text_of(r)
    _step(s, "definition(llm)", t0)


# ---------------------------------------------------------------- 그래프
def run(question: str, usage: llm.Usage | None = None) -> dict:
    usage = usage or llm.Usage()
    s = State(question=question, today=tools.today().isoformat(), latest=tools.latest().isoformat())
    t_all = time.time()
    _run(s, usage)
    tables = [t for q in s.queries for t in q["tables"]]
    return {"mode": f"pipeline_{variant()}", "variant": variant(), "question": question, "answer": s.answer,
            "exit": s.exit, "route": s.route.get("route") or s.exit, "answer_type": s.route.get("answer_type"),
            "period": s.period, "related": s.related, "lint": s.lint,
            "sql": [t["sql"] for t in tables], "tables": [{"columns": t["columns"], "rows": t["rows"]} for t in tables],
            "steps": s.steps, "seconds": round(time.time() - t_all, 1), "usage": usage.as_dict()}


def _run(s: State, usage) -> None:
    t0 = time.time()
    v = rules.check_vague(s.question)
    _step(s, "vague(code)", t0, **v)
    if v["clarify"]:
        s.exit, s.answer = "clarify", CLARIFY
        return
    t0 = time.time()
    sc = rules.check_scope(s.question)
    _step(s, "scope(code)", t0, **sc)
    if sc["out_of_scope"]:
        s.exit, s.answer = "out_of_scope", OOS
        return
    node_router(s, usage)
    route = s.route["route"]
    if route in ("out_of_scope", "clarify"):
        s.exit, s.answer = route, OOS if route == "out_of_scope" else CLARIFY
        return
    if route == "definition":
        s.exit = "definition"
        node_definition(s, usage)
        return
    node_period(s)
    if s.period.get("status") == "clarify":
        s.exit, s.answer = "clarify", CLARIFY
        return
    if s.period.get("status") == "no_data":
        s.exit, s.answer = "no_data", f"요청하신 기간의 데이터가 아직 없습니다. (데이터 최신일: {s.latest})"
        return
    suffix = s.period["suffix"]
    node_query(s, usage, f"{s.route['query']} {suffix}", "sql(llm+code)")
    asked = {s.route["query"]}
    for _ in range(2 if s.route["answer_type"] == "analysis" else 1):
        out = node_sufficiency(s, usage)
        if out["ok"] or not out["follow_up"].strip() or out["follow_up"] in asked:
            break
        asked.add(out["follow_up"])
        node_query(s, usage, f"{out['follow_up'].strip()} {suffix}", "sql_more(llm+code)")
    node_answer(s, usage)
    node_lint(s)
    node_related(s, usage)
