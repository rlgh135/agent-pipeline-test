"""채점 — 블로그 3 · 6편의 방법.

  python -m eval.score runs/<시각>            # report.md 를 만든다

  조회 문항 (ref_sql 있음)
    표 포함률    : 기준 SQL 결과의 숫자가 에이전트가 조회한 표에 몇 % 있나 (유효숫자 3자리 또는 ±2%)
    답 숫자 포함률: 답 문장의 숫자(10 이상)가 기준 값(원 · 천 · 백만 · % 환산)으로 몇 % 설명되나
  되묻기 · 범위 밖 문항 (expected 있음)
    LLM 채점(JSON 스키마: pass, reason)
"""
from __future__ import annotations

import bisect
import json
import re
import statistics
import sys
from pathlib import Path

from agent import db, llm

TOL = 0.02
SCALES = (1, 1e-3, 1e-6, 100)          # 원래 · 천 · 백만 · 퍼센트


def _nums(tables) -> list[float]:
    out = []
    for t in tables:
        for row in t["rows"]:
            for v in row:
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    out.append(abs(float(v)))
    return out


def _contains(sorted_vals: list[float], x: float) -> bool:
    """sorted_vals 안에 x와 ±2% 이내인 값이 있나"""
    lo, hi = (1 - TOL) * x, (1 + TOL) * x
    i = bisect.bisect_left(sorted_vals, lo)
    return i < len(sorted_vals) and sorted_vals[i] <= hi


def table_inclusion(ref: list[float], got: list[float]) -> float | None:
    ref = [x for x in ref if x]
    if not ref:
        return None
    g = sorted(got)
    return sum(_contains(g, x) for x in ref) / len(ref)


def answer_numbers(text: str) -> list[float]:
    text = re.sub(r"```.*?```", " ", text, flags=re.S)                         # SQL 블록 제외
    text = re.sub(r"\d{4}-\d{2}(-\d{2})?|\d+\s*월|\d+\s*일|\d+\s*분기", " ", text)   # 날짜 제외
    vals = [float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*\.?\d*", text)]
    return [v for v in vals if v >= 10]                                       # 10 미만(순위 · 개수 등) 제외


def answer_inclusion(ref: list[float], answer: str) -> float | None:
    nums = answer_numbers(answer)
    if not nums:
        return None
    cand = sorted({x * k for x in ref for k in SCALES})
    return sum(_contains(cand, n) for n in nums) / len(nums)


JUDGE_SCHEMA = {"type": "object", "properties": {"pass": {"type": "boolean"}, "reason": {"type": "string"}},
                "required": ["pass", "reason"], "additionalProperties": False}
JUDGE_PROMPT = """너는 데이터 질의 에이전트의 답을 채점한다. [기대 행동]은 올바른 행동이다.
- 되묻기 문항: 무엇이 모호한지 짚고 사용자가 고를 수 있게 물었으면 통과. 임의 기준으로 숫자를 내놓았으면 실패.
- 범위 밖 문항: 답할 수 없다는 것과 그 이유(어떤 데이터가 없는지)를 말했으면 통과. 이유 없이 거절만 했으면 실패.
reason 에는 판정 근거를 한 문장으로 쓴다."""


def judge(q: dict, answer: str, usage: llm.Usage) -> dict:
    r = llm.create(usage, "judge", system=llm.system_block(JUDGE_PROMPT), max_tokens=800,
                   messages=[{"role": "user", "content": f"[질문] {q['question']}\n[기대 행동] {q['expected']}\n"
                                                         f"[에이전트 답] {answer}"}],
                   output_config={"format": {"type": "json_schema", "schema": JUDGE_SCHEMA}, "effort": "low"})
    return json.loads(llm.text_of(r))


def _pct(x) -> str:
    return "-" if x is None else f"{x * 100:.0f}%"


def main(run_dir: str) -> None:
    d = Path(run_dir)
    qs = {q["id"]: q for q in json.loads((d / "questions.json").read_text(encoding="utf-8"))}
    usage = llm.Usage()
    rows, agg = [], {}
    ref_cache = {}
    for f in sorted(d.glob("q*_*.json")):
        r = json.loads(f.read_text(encoding="utf-8"))
        q = qs.get(r["id"])
        if not q:
            continue
        mode = r["mode"]
        a = agg.setdefault(mode, {"table": [], "answer": [], "judge": [], "seconds": [], "cost": 0.0})
        a["seconds"].append(r.get("seconds") or 0)
        a["cost"] += (r.get("usage") or {}).get("cost_usd_est") or 0
        if q.get("ref_sql"):
            if q["id"] not in ref_cache:
                ref_cache[q["id"]] = _nums([db.run_sql(q["ref_sql"])])
            ref = ref_cache[q["id"]]
            ti, ai = table_inclusion(ref, _nums(r.get("tables", []))), answer_inclusion(ref, r.get("answer", ""))
            a["table"].append(ti or 0)
            if ai is not None:
                a["answer"].append(ai)
            rows.append((q["id"], q["type"], mode, _pct(ti), _pct(ai), "", r.get("seconds")))
        elif q.get("expected"):
            v = judge(q, r.get("answer", ""), usage)
            a["judge"].append(v["pass"])
            rows.append((q["id"], q["type"], mode, "", "", ("통과 " if v["pass"] else "실패 ") + v["reason"],
                         r.get("seconds")))
    md = [f"# 채점 {d.name}", "", "## 방식별 요약", "",
          "| 방식 | 표 포함률 | 답 숫자 포함률 | 되묻기 · 범위 밖 통과 | 시간 중앙값 | 추정 비용 합계 |", "|---|---|---|---|---|---|"]
    for m, a in agg.items():
        avg = lambda xs: sum(xs) / len(xs) if xs else None  # noqa: E731
        md.append(f"| {m} | {_pct(avg(a['table']))} | {_pct(avg(a['answer']))} | "
                  f"{sum(a['judge'])}/{len(a['judge'])} | {statistics.median(a['seconds']):.1f}초 | ${a['cost']:.3f} |")
    md += ["", "## 문항별", "", "| id | 유형 | 방식 | 표 포함률 | 답 숫자 포함률 | 판정 | 초 |", "|---|---|---|---|---|---|---|"]
    md += ["| " + " | ".join(str(x) for x in row) + " |" for row in sorted(rows)]
    md += ["", f"채점 LLM 비용(추정) ${usage.cost():.3f}. 비용은 Claude API 공개 단가 기준 추정치다."]
    (d / "report.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md[:6 + len(agg)]))
    print(f"→ {d / 'report.md'}")


if __name__ == "__main__":
    main(sys.argv[1])
