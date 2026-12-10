"""코드로 처리하는 규칙 — "같은 질문이면 반드시 같은 결과"가 나와야 하는 일은 모델에게 맡기지 않는다.

  resolve_period  모델이 고른 '기간 종류'(JSON) → 실제 날짜 범위
  check_vague     "요즘"처럼 기간이 모호한 질문 → 되묻기
  check_scope     이 데이터로 답할 수 없는 질문(이익 · 원가 · 재고 등) → 범위 밖
  lint            답 문장의 숫자가 조회 결과(또는 그 환산 · 파생값)로 설명되는지 대조(기록만)
"""
from __future__ import annotations

import bisect
import calendar
import re
from datetime import date, timedelta

PERIOD_BASES = ["default", "this_month", "last_month", "month_range", "this_week", "last_week", "last_n_days",
                "last_n_weeks", "last_n_months", "ytd", "quarter", "half", "year", "explicit", "unresolved"]
COMPARES = ["none", "yoy", "prev_period", "explicit", "unspecified"]


# ---------------------------------------------------------------- 기간
def _month_end(y: int, m: int) -> date:
    return date(y, m, calendar.monthrange(y, m)[1])


def _add_months(y: int, m: int, k: int) -> tuple[int, int]:
    t = y * 12 + (m - 1) + k
    return t // 12, t % 12 + 1


def _shift_year(d: date, k: int) -> date:
    try:
        return d.replace(year=d.year + k)
    except ValueError:  # 2/29
        return d.replace(year=d.year + k, day=28)


def _md(s: str, year: int) -> date:
    s = str(s).strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return date.fromisoformat(s)
    if re.fullmatch(r"\d{2}-\d{2}", s):
        return date.fromisoformat(f"{year}-{s}")
    raise ValueError(f"날짜 형식 오류: {s}")


def resolve_period(p: dict, today: date, latest: date) -> dict:
    """p 예: {"base": "last_month", "compare": "prev_period"} → {"from", "to", "cmp_from", "cmp_to", "suffix"}"""
    base, cmp = p.get("base", "default"), p.get("compare", "none")
    n = int(p.get("n") or 0)
    year = int(p["year"]) if p.get("year") else latest.year
    in_progress, unit = False, "range"

    if base in ("default", "this_month"):
        a, b, in_progress, unit = latest.replace(day=1), latest, True, "month"
    elif base == "last_month":
        y, m = _add_months(latest.year, latest.month, -1)
        a, b, unit = date(y, m, 1), _month_end(y, m), "month"
    elif base == "month_range":
        def ym(s):
            s = str(s)
            return (int(s[:4]), int(s[5:7])) if len(s) >= 7 else (year, int(s))
        (y1, m1), (y2, m2) = ym(p["from_month"]), ym(p.get("to_month") or p["from_month"])
        a, b, unit = date(y1, m1, 1), _month_end(y2, m2), "month"
        in_progress = a <= latest <= b
    elif base == "this_week":
        a, b, in_progress, unit = latest - timedelta(days=latest.weekday()), latest, True, "week"
    elif base == "last_week":
        mon = latest - timedelta(days=latest.weekday())
        a, b, unit = mon - timedelta(days=7), mon - timedelta(days=1), "week"
    elif base == "last_n_days":
        a, b = latest - timedelta(days=n - 1), latest
    elif base == "last_n_weeks":      # 끝난 주만
        mon = latest - timedelta(days=latest.weekday())
        if latest.weekday() == 6:
            mon += timedelta(days=7)
        a, b = mon - timedelta(days=7 * n), mon - timedelta(days=1)
    elif base == "last_n_months":     # 끝난 달만
        full = _month_end(latest.year, latest.month) == latest
        y, m = (latest.year, latest.month) if full else _add_months(latest.year, latest.month, -1)
        y0, m0 = _add_months(y, m, -(n - 1))
        a, b = date(y0, m0, 1), _month_end(y, m)
    elif base == "ytd":
        a, b = date(latest.year, 1, 1), latest
    elif base == "quarter":
        q = int(p["quarter"])
        a, b = date(year, 3 * q - 2, 1), _month_end(year, 3 * q)
    elif base == "half":
        h = int(p["half"])
        a, b = date(year, 6 * h - 5, 1), _month_end(year, 6 * h)
    elif base == "year":
        a, b = date(year, 1, 1), date(year, 12, 31)
    elif base == "explicit":
        a, b = _md(p["from"], year), _md(p.get("to") or p["from"], year)
    elif base == "unresolved":
        return {"status": "clarify", "reason": "날짜를 정할 수 없는 기간"}
    else:
        raise ValueError(f"알 수 없는 기간 종류: {base}")

    future = a > latest
    if not future:
        b = min(b, latest)                       # 미래 구간은 데이터 최신일까지
    out = {"status": "no_data" if future else "ok", "from": a.isoformat(), "to": b.isoformat(),
           "compare": cmp, "latest": latest.isoformat()}

    ca = cb = None
    if cmp == "yoy":
        ca, cb = _shift_year(a, -1), _shift_year(b, -1)
    elif cmp == "prev_period":
        if unit == "month":
            y, m = _add_months(a.year, a.month, -1)
            ca = date(y, m, 1)
            cb = date(y, m, min(b.day, calendar.monthrange(y, m)[1])) if in_progress else _month_end(y, m)
        elif unit == "week":
            ca, cb = a - timedelta(days=7), b - timedelta(days=7)
        else:
            days = (b - a).days + 1
            ca, cb = a - timedelta(days=days), a - timedelta(days=1)
    elif cmp == "explicit" and p.get("compare_from"):
        ca, cb = _md(p["compare_from"], year), _md(p.get("compare_to") or p["compare_from"], year)
    elif cmp == "unspecified":
        out.update(status="clarify", reason="비교 기준 없음")

    if ca:
        out["cmp_from"], out["cmp_to"] = ca.isoformat(), cb.isoformat()
        out["suffix"] = f"(조회 기간: {out['from']} ~ {out['to']}, 비교 기간: {out['cmp_from']} ~ {out['cmp_to']})"
    else:
        out["suffix"] = f"(조회 기간: {out['from']} ~ {out['to']})"
    return out


# ---------------------------------------------------------------- 되묻기 (형식적으로 모호한 기간)
VAGUE = ["요즘", "근래", "얼마 전", "저번", "일전", "초반", "중반", "후반", "피크", "성수기", "비수기",
         "그때", "그 기간", "해당 기간", "특정 기간", "recently", "lately", "these days"]
PERIOD_WORDS = re.compile(r"\d+\s*월|\d+\s*일|이번 달|지난달|전년|작년|올해|어제|이번 주|지난주|분기|반기|\d{4}")


def check_vague(q: str, prev: str = "") -> dict:
    hits = [w for w in VAGUE if w in q]
    if re.search(r"최근(?!\s*\d)", q):
        hits.append("최근")
    if hits and PERIOD_WORDS.search(prev or ""):
        return {"clarify": False, "inherit": True, "hit": hits}     # 직전 질문의 기간을 이어받는다
    return {"clarify": bool(hits), "hit": hits}


# ---------------------------------------------------------------- 범위 밖 (이 데이터에 없는 지표)
OUT_OF_SCOPE = {
    "이익 · 원가": ["영업이익", "순이익", "이익률", "마진", "원가", "매출원가", "COGS", "손익", "수익성"],
    "재고": ["재고", "재고 회전", "품절"],
    "비용": ["광고비", "마케팅 비용", "물류비", "배송비", "인건비", "ROAS"],
    "고객 개인 정보": ["회원 이름", "전화번호", "주소", "개인정보"],
}
NEG = re.compile(r"(말고|빼고|제외|without)")


def check_scope(q: str) -> dict:
    for area, words in OUT_OF_SCOPE.items():
        for w in sorted(words, key=len, reverse=True):
            i = q.find(w)
            if i >= 0 and not NEG.search(q[i + len(w):i + len(w) + 8]):
                return {"out_of_scope": True, "area": area, "hit": w}
    return {"out_of_scope": False}


# ---------------------------------------------------------------- 숫자 대조 (기록만, 답을 고치지 않는다)
NUM = re.compile(r"(?<![\w.])-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|(?<![\w.])-?\d+(?:\.\d+)?")


def _scaled(x: float):
    a = abs(x)
    return (a, a / 1e8, a / 1e4, a / 1e6, a / 1e3, a * 100)    # 원 · 억 · 만 · 백만 · 천 · %


def lint(answer: str, tables: list[dict]) -> dict:
    """표 값(direct)과 표 값에서 바로 나오는 파생값(차이 · 증감률 · 비중 · 열 합계)은 통과, 나머지는 경고."""
    direct, derived = set(), set()
    for t in tables:
        rows = []
        for row in t.get("rows", []):
            nums = []
            for v in row:
                try:
                    nums.append(float(v))
                except (TypeError, ValueError):
                    pass
            rows.append(nums)
            for v in nums:
                direct.update(_scaled(v))
        groups = list(rows)
        for c in range(max((len(r) for r in rows), default=0)):
            col = [r[c] for r in rows if len(r) > c]
            derived.update(_scaled(sum(col)))
            if len(col) <= 200:
                groups.append(col)
        for g in groups:
            g = g[:200]
            for i, x in enumerate(g):
                for y in g[i + 1:]:
                    for p, q in ((x, y), (y, x)):
                        derived.update(_scaled(p - q))
                        if q:
                            derived.update(_scaled(p / q))
                            derived.update(_scaled((p - q) / q))
    ds, vs = sorted(direct), sorted(derived)

    def near(arr, x, tol):
        i = bisect.bisect_left(arr, x - tol)
        return i < len(arr) and arr[i] <= x + tol

    text = re.sub(r"\d{4}-\d{2}(-\d{2})?|\d+일|\d+월", " ", answer)
    warn, der, checked = [], [], 0
    for m in NUM.finditer(text):
        s = m.group().replace(",", "")
        x = float(s)
        dec = len(s.split(".")[1]) if "." in s else 0
        if abs(x) < 10 and dec == 0:
            continue
        checked += 1
        tol = 0.5 * 10 ** -dec + 1e-9
        if near(ds, abs(x), tol):
            continue
        (der if near(vs, abs(x), tol) else warn).append(m.group())
    return {"checked": checked, "derived": der, "warnings": warn}
