"""방식 A — 단일 에이전트: 큰 프롬프트 하나 + 도구 7개. 무엇을 몇 번 부를지는 모델이 정한다(tool-use 루프)."""
from __future__ import annotations

import time

from . import llm, prompts, tools

MAX_TURNS = 30


def ask(question: str, effort: str = "medium", usage: llm.Usage | None = None) -> dict:
    usage = usage or llm.Usage()
    sess = tools.Session()
    t0 = time.time()
    header = f"[오늘] {tools.today()}\n[데이터 최신일] {tools.latest()}\n[사용자 질문] {question}"
    messages = [{"role": "user", "content": header}]
    steps, answer, stop = [], "", ""
    for _ in range(MAX_TURNS):
        r = llm.create(usage, "single", system=llm.system_block(prompts.single()), tools=tools.api_tools(),
                       messages=messages, cache_control={"type": "ephemeral"},     # 대화 꼬리 자동 캐시
                       output_config={"effort": effort})
        messages.append({"role": "assistant", "content": r.content})
        stop = r.stop_reason
        if stop == "pause_turn":
            continue
        calls = [b for b in r.content if b.type == "tool_use"]
        if stop != "tool_use" or not calls:                    # 도구를 더 안 부르면 = 답 완성
            answer = llm.text_of(r)
            break
        results = []
        for b in calls:                                         # 모델이 부른 도구를 실제로 실행
            ts = time.time()
            out, err = sess.call(b.name, b.input or {})
            steps.append({"tool": b.name, "input": b.input, "error": err,
                          "seconds": round(time.time() - ts, 2), "output": out[:800]})
            results.append({"type": "tool_result", "tool_use_id": b.id, "content": out, "is_error": err})
        messages.append({"role": "user", "content": results})  # 한 턴의 결과는 한 메시지로
    else:
        answer = "(최대 턴 수를 넘어 중단했습니다)"
    return {"mode": "single", "question": question, "answer": answer, "stop_reason": stop, "steps": steps,
            "sql": [t["sql"] for t in sess.tables],
            "tables": [{"columns": t["columns"], "rows": t["rows"]} for t in sess.tables],
            "route": _route(steps, sess.tables), "seconds": round(time.time() - t0, 1), "usage": usage.as_dict()}


def _route(steps: list, tables: list) -> str:
    """단일 에이전트는 판정을 따로 내지 않으므로 도구 기록으로 추정한다."""
    out = {s["tool"]: s["output"] for s in steps}
    if '"out_of_scope": true' in out.get("check_scope", ""):
        return "out_of_scope"
    if '"clarify": true' in out.get("check_vague", ""):
        return "clarify"
    return "query" if tables else "clarify_or_other"
