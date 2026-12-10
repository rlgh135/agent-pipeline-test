"""도구 정의(JSON 스키마) + 실행기. 방식 A는 7개 전부, 방식 B의 SQL 노드는 run_sql · distinct_values 만 쓴다."""
from __future__ import annotations

import datetime as dt
import os

from . import db, rules

TOOLS = [
    {"name": "describe_view", "description": "지표 뷰 shop_metrics 의 차원 · 지표 정의(이름, 표시명, 설명, 식, 동의어)를 돌려준다.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "distinct_values", "description": "차원 컬럼 하나의 실제 값 목록을 돌려준다(최대 50개).",
     "input_schema": {"type": "object", "properties": {"column": {"type": "string"}}, "required": ["column"]}},
    {"name": "run_sql", "description": "shop_metrics 를 조회하는 SELECT 한 문장을 실행하고 결과 표(columns, rows)를 돌려준다.",
     "input_schema": {"type": "object", "properties": {"sql": {"type": "string"}}, "required": ["sql"]}},
    {"name": "check_vague", "description": "질문의 기간 표현이 모호한지(되물어야 하는지) 검사한다.",
     "input_schema": {"type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"]}},
    {"name": "check_scope", "description": "이 데이터로 답할 수 없는 질문(이익 · 원가 · 재고 · 비용 · 개인 정보)인지 검사한다.",
     "input_schema": {"type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"]}},
    {"name": "resolve_period",
     "description": "기간 종류(JSON)를 실제 날짜 범위로 바꾼다. 날짜를 직접 계산하지 말고 이 도구를 쓴다.",
     "input_schema": {"type": "object", "properties": {
         "base": {"type": "string", "enum": rules.PERIOD_BASES},
         "compare": {"type": "string", "enum": rules.COMPARES},
         "n": {"type": "integer"}, "year": {"type": "integer"}, "quarter": {"type": "integer"},
         "half": {"type": "integer"}, "from_month": {"type": "string"}, "to_month": {"type": "string"},
         "from": {"type": "string"}, "to": {"type": "string"},
         "compare_from": {"type": "string"}, "compare_to": {"type": "string"}},
         "required": ["base", "compare"]}},
    {"name": "lint", "description": "답 초안의 숫자가 지금까지 조회한 표의 값(또는 환산 · 파생값)과 맞는지 대조한다.",
     "input_schema": {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]}},
]


def api_tools(names: list[str] | None = None) -> list[dict]:
    return [t for t in TOOLS if names is None or t["name"] in names]


def today() -> dt.date:
    return dt.date.fromisoformat(os.environ["AGENT_TODAY"]) if os.environ.get("AGENT_TODAY") else dt.date.today()


def latest() -> dt.date:
    d = dt.date.fromisoformat(db.latest_date())
    cap = os.environ.get("AGENT_LATEST")               # 실험 재현용 기준 시점 고정
    return min(d, dt.date.fromisoformat(cap)) if cap else d


class Session:
    """한 질문 동안 조회한 표를 모아 둔다(숫자 대조 · 채점에 쓴다)."""

    def __init__(self):
        self.tables: list[dict] = []

    def call(self, name: str, args: dict) -> tuple[str, bool]:
        try:
            if name == "describe_view":
                out = db.view_text(with_expr=True)
            elif name == "distinct_values":
                out = db.dumps(db.distinct_values(args["column"]))
            elif name == "run_sql":
                res = db.run_sql(args["sql"])
                self.tables.append({"sql": args["sql"], **res})
                out = db.dumps(res)
            elif name == "check_vague":
                out = db.dumps(rules.check_vague(args["question"]))
            elif name == "check_scope":
                out = db.dumps(rules.check_scope(args["question"]))
            elif name == "resolve_period":
                out = db.dumps({**rules.resolve_period(args, today(), latest()), "today": today().isoformat()})
            elif name == "lint":
                out = db.dumps(rules.lint(args["answer"], self.tables))
            else:
                return f"알 수 없는 도구: {name}", True
            return out, False
        except Exception as e:  # noqa: BLE001  오류는 사유만 모델에게 돌려준다
            return f"오류: {type(e).__name__}: {str(e)[:300]}", True
