"""프롬프트 조립 — 같은 원문(prompts/rules.md, templates.md)을 방식별로 다르게 붙인다.

- 방식 A(단일): 원문 대부분을 한 덩어리로.
- 방식 B(파이프라인): 노드마다 필요한 절만 잘라서. variant 로 b1 / b2 를 고른다.
  b1 = 첫 실험. SQL 노드에 '합계 먼저'의 1번만 잘라 주고, 뷰 정의를 주지 않는다(일부러 남긴 약점).
  b2 = 보강. SQL 노드에 원 질문 · 답변 유형 · 뷰 정의 요약 · 조회 범위 규칙, 충분성 노드에 체크리스트.
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from . import db

HERE = Path(__file__).resolve().parent / "prompts"


def _sections(text: str, level: str) -> dict[str, str]:
    """'## 5-1. 제목' → 키 '5-1'. 같은 단계 또는 더 큰 제목에서 끊는다."""
    out, cur, buf = {}, None, []
    pat = re.compile(rf"^{re.escape(level)} (\S+)")
    stops = tuple("#" * k + " " for k in range(1, len(level) + 1))
    for line in text.splitlines():
        m = pat.match(line)
        if m or (cur and line.startswith(stops)):
            if cur:
                out[cur] = "\n".join(buf).strip()
            cur, buf = (m.group(1).rstrip("."), [line]) if m else (None, [])
        elif cur:
            buf.append(line)
    if cur:
        out[cur] = "\n".join(buf).strip()
    return out


@lru_cache(maxsize=1)
def rules() -> dict[str, str]:
    return _sections((HERE / "rules.md").read_text(encoding="utf-8"), "##")


@lru_cache(maxsize=1)
def templates() -> dict[str, str]:
    text = (HERE / "templates.md").read_text(encoding="utf-8")
    return {**_sections(text, "##"), **_sections(text, "###")}


def _join(*parts: str) -> str:
    return "\n\n".join(p for p in parts if p)


def _all_templates() -> str:
    """SQL 틀 전체(사용법 · T01~T10 · 용어 사전). 맨 위 제목 줄만 뺀다."""
    text = (HERE / "templates.md").read_text(encoding="utf-8")
    return text[text.index("## 0."):].strip()


# ---------------------------------------------------------------- 방식 A
def single() -> str:
    r = rules()
    return _join(r["1"], r["2"], r["3"], r["4"], r["5-1"], r["6"], r["7-1"], r["8"], _all_templates())


# ---------------------------------------------------------------- 방식 B
def router() -> str:
    r = rules()
    return _join(
        "너는 질문 분류기다. 사용자 질문을 읽고 어디로 보낼지와 기간 종류를 JSON으로만 답한다.",
        r["1"], r["3"], r["8"],
        "## 조회할 수 있는 것\n"
        "- 지표: 순매출 · 총매출 · 주문 수 · 판매 수량 · 평균 판매 단가 · 방문 세션 · 이탈률 · 장바구니 담기율 · 전환율\n"
        "- 나누는 기준: 날짜 · 지역 · 판매 채널 · 디바이스 · 입점사 · 브랜드 · 카테고리\n"
        "- 위 지표를 위 기준으로 나누거나 기간끼리 비교하는 질문, 그 변화의 원인을 묻는 질문은 모두 query 다.\n\n"
        "## 분류\n"
        "- route: query(조회해서 답함) · definition(지표 뜻을 묻는 질문) · out_of_scope(위 지표로 답할 수 없음) · clarify(되물어야 함)\n"
        "- answer_type: single(값 하나) · kpi_compare(대상별 · 기간 비교) · analysis(원인 · 분석) · none(조회 안 함)\n"
        "- period: 기간 '종류'만 고른다. 날짜 계산은 코드가 한다. 말하지 않은 칸은 숫자 0, 문자열 빈 값.\n"
        "- query: 조회 담당에게 보낼 한 문장 질문. 기간은 빼고 무엇을 어떤 기준으로 볼지만 쓴다.",
    )


B2_SQL = """## 조회 범위 (b2 보강)
- 입력에는 [사용자 원 질문] · [답변 유형] · [이번 조회 질문]이 있다. SQL은 이번 조회 질문에 맞추되, 사용자 원 질문에 답하는 데 필요한 조회를 빠뜨리지 않는다.
- 답변 유형이 kpi_compare · analysis 면 합계 · 소계 행을 함께 받는다. 기준이 둘 이상이면 따로따로가 아니라 ROLLUP 한 번으로 교차 조회한다.
- analysis 면 변화 요인 분해(매출 → 수량 · 평균 단가, 합계 → 하위 구성, 비율 → 분자 · 분모)에 필요한 지표를 함께 조회한다.
- 비율 지표는 분자 · 분모를 함께 조회한다.
- 진행 중인 기간을 비교하면 데이터 일수 · 잠정치 일수를 한 번 확인한다.
- 차원 · 지표 이름과 뜻은 아래 '지표 뷰 정의'가 정본이다(예: '입점사'는 표시명 · 동의어가 '입점사'인 차원)."""

SQL_HEAD = ("너는 데이터 조회 담당이다. 질문 하나를 받아 `shop_metrics` 조회 SQL을 만들고 `run_sql` 도구로 실행한다.\n"
            "- SQL은 아래 틀을 골라 빈칸만 채운다.\n"
            "- 질문 끝의 (조회 기간 …, 비교 기간 …) 날짜를 그대로 쓴다. 기간을 다시 계산하거나 넓히지 않는다.\n"
            "- 차원 값이 확실하지 않으면 `distinct_values`로 확인한다. 실행 오류가 나면 고쳐서 다시 실행한다.\n"
            "- 필요한 데이터를 다 받았으면 도구를 더 부르지 말고, 무엇을 조회했는지 한 문장만 쓰고 끝낸다. 답 문장은 쓰지 않는다.")


def sql(variant: str = "b2") -> str:
    r = rules()
    if variant == "b2":
        return _join(SQL_HEAD, B2_SQL, r["4"], r["5-1"], _all_templates(), db.view_text(with_expr=False))
    first_rule = r["5-1"].split("\n2.")[0]          # ← b1: '합계 먼저'의 1번만 잘라 준다
    return _join(SQL_HEAD, r["4"], first_rule, _all_templates())


B2_SUFF = """## 추가 규칙 (b2 보강 — 위 '충분' 조건보다 우선)
아래 중 하나라도 빠졌으면 ok=false 로 그 조회를 요청한다. 이미 같은 내용을 조회했으면 ok=true.
- 대상별로 나눈 질문(kpi_compare · analysis)인데 전체 합계(또는 소계) 행이 없다.
- 비율 지표인데 분자 · 분모 값이 없다.
- 진행 중인 기간을 비교하는데 데이터 일수 · 잠정치 확인이 없다.
- analysis 인데 변화 요인 분해(수량 · 평균 단가, 하위 구성, 분자 · 분모)가 없다.
- 두 기준으로 나눠 달라는데 교차 조회가 없다."""

SUFF_TAIL = "출력은 JSON 스키마를 따른다. 충분하면 ok=true. 부족하면 ok=false 와 추가로 조회할 질문 하나(follow_up)."


def sufficiency(answer_type: str, variant: str = "b2") -> str:
    r = rules()
    if variant == "b2":
        return _join(r["7"], r["7-1"], B2_SUFF, SUFF_TAIL)
    return _join(r["7"], r["7-1"] if answer_type == "analysis" else "", SUFF_TAIL)


def answer() -> str:
    r = rules()
    return _join("너는 조회 결과 표를 읽고 사용자에게 답을 쓰는 데이터 분석가다. 숫자는 표에서만 가져온다.",
                 r["1"], r["6"])


def related() -> str:
    return ("사용자 질문과 답을 보고, 이어서 물어볼 만한 질문 3개를 JSON으로 낸다. "
            "같은 데이터(주문 · 방문 지표)로 답할 수 있는 질문만, 한 문장씩 짧게.")


def definition() -> str:
    return _join("너는 지표 정의를 설명하는 도우미다. 아래 정의에 있는 내용만으로 짧게 답한다. 내부 컬럼 이름은 쓰지 않는다.",
                 db.view_text(with_expr=True))
