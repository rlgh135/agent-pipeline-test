"""실행기 — 같은 질문을 여러 방식으로 돌려 답 · 시간 · 토큰 · 비용을 나란히 남긴다.

  python run.py "지난달 지역별 순매출을 전월과 비교해 줘"              # 세 방식 모두
  python run.py --mode b2 "질문1" "질문2"
  python run.py --file eval/questions.json --today 2025-06-21 --latest 2025-06-20
  python -m eval.score runs/<시각>                                       # 채점

방식(--mode): single(A) · b1 · b2(파이프라인) · all
결과: runs/<시각>/<id>_<mode>.json · .md, summary.md
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def load_questions(args) -> list[dict]:
    qs = [{"id": f"q{i}", "question": q} for i, q in enumerate(args.questions, 1)]
    if args.file:
        qs += json.loads(Path(args.file).read_text(encoding="utf-8"))
    if args.only:
        keep = set(args.only.split(","))
        qs = [q for q in qs if q["id"] in keep]
    return qs


def run_one(mode: str, q: str, effort: str) -> dict:
    from agent import pipeline, single
    try:
        if mode == "single":
            return single.ask(q, effort)
        os.environ["PIPELINE_VARIANT"] = mode
        return pipeline.run(q)
    except Exception as e:  # noqa: BLE001  한 문항 실패가 전체를 멈추지 않게
        return {"mode": mode, "question": q, "answer": "", "error": f"{type(e).__name__}: {e}",
                "trace": traceback.format_exc()[-2000:], "usage": {}, "seconds": 0}


def to_md(r: dict) -> str:
    u = r.get("usage") or {}
    md = [f"# [{r['mode']}] {r['question']}", "",
          f"- 시간 {r.get('seconds')}초 · LLM 호출 {u.get('calls')}회 · 입력 {u.get('total_input')} "
          f"(캐시 읽기 {u.get('cache_read')}, 캐시 쓰기 {u.get('cache_write')}, 일반 {u.get('input')}) · "
          f"출력 {u.get('output')} · 추정 ${u.get('cost_usd_est')}"]
    if r.get("error"):
        md += ["", f"**오류**: {r['error']}"]
    md += ["", "## 답", "", r.get("answer", ""), "", "## 단계"]
    md += [f"- {json.dumps(s, ensure_ascii=False, default=str)[:500]}" for s in r.get("steps", [])]
    if r.get("sql"):
        md += ["", "## SQL", "", "```sql", "\n\n".join(r["sql"]), "```"]
    return "\n".join(md) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("questions", nargs="*")
    ap.add_argument("--file")
    ap.add_argument("--only", help="쉼표로 구분한 문항 id")
    ap.add_argument("--mode", default="all", choices=["single", "b1", "b2", "all"])
    ap.add_argument("--effort", default="medium")
    ap.add_argument("--today", help="오늘이라고 칠 날짜 (YYYY-MM-DD)")
    ap.add_argument("--latest", help="데이터 최신일이라고 칠 날짜 (YYYY-MM-DD)")
    args = ap.parse_args()
    if args.today:
        os.environ["AGENT_TODAY"] = args.today
    if args.latest:
        os.environ["AGENT_LATEST"] = args.latest

    from agent import llm
    qs = load_questions(args)
    if not qs:
        sys.exit("질문이 없습니다")
    modes = ["single", "b1", "b2"] if args.mode == "all" else [args.mode]
    out = ROOT / "runs" / dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    out.mkdir(parents=True)
    (out / "questions.json").write_text(json.dumps(qs, ensure_ascii=False, indent=1), encoding="utf-8")
    rows = []
    for q in qs:
        for m in modes:
            r = run_one(m, q["question"], args.effort)
            r["id"], r["mode"] = q["id"], m
            (out / f"{q['id']}_{m}.json").write_text(json.dumps(r, ensure_ascii=False, indent=1, default=str),
                                                     encoding="utf-8")
            (out / f"{q['id']}_{m}.md").write_text(to_md(r), encoding="utf-8")
            u = r.get("usage") or {}
            rows.append((q["id"], m, r.get("seconds"), u.get("calls"), u.get("total_input"), u.get("cache_read"),
                         u.get("output"), u.get("cost_usd_est"), "오류" if r.get("error") else "ok"))
            print(f"{q['id']} {m:6s} {rows[-1][-1]} · {r.get('seconds')}s · 호출 {u.get('calls')} · "
                  f"입력 {u.get('total_input')} · ${u.get('cost_usd_est')}", flush=True)
    md = [f"# 실행 {out.name} (모델 {llm.MODEL}, 오늘 {os.environ.get('AGENT_TODAY', '시스템 날짜')}, "
          f"최신일 {os.environ.get('AGENT_LATEST', 'DB 기준')})", "",
          "| id | 방식 | 초 | LLM 호출 | 입력 토큰(합) | 캐시 읽기 | 출력 | 추정 $ | 상태 |", "|---|---|---|---|---|---|---|---|---|"]
    md += ["| " + " | ".join(str(x) for x in row) + " |" for row in rows]
    (out / "summary.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"→ {out}")


if __name__ == "__main__":
    main()
