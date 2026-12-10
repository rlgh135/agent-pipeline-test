"""DuckDB 조회 — SQL 안전 검사 + 실행. 두 방식이 같은 함수를 쓴다.

안전장치는 프롬프트가 아니라 코드와 권한에 둔다.
  1. SELECT / WITH 로 시작하는 한 문장만
  2. 쓰기 · 권한 · 파일 접근 명령 차단
  3. 허용된 뷰(shop_metrics)만
  4. 읽기 전용 연결, 결과 행 수 상한
"""
from __future__ import annotations

import datetime as dt
import decimal
import json
import re
import threading
from pathlib import Path

import duckdb
import yaml

DATA = Path(__file__).resolve().parents[1] / "data"
DB_PATH = DATA / "shop.duckdb"
VIEW = "shop_metrics"
ALLOWED = {VIEW}
MAX_ROWS = 300

_BLOCKED = re.compile(r"\b(insert|update|delete|drop|alter|create|replace|grant|revoke|attach|detach|copy|"
                      r"export|import|install|load|pragma|set|call|checkpoint|vacuum)\b", re.I)
_FUNCS = re.compile(r"\b(read_\w+|glob|getenv)\s*\(", re.I)
_FROM = re.compile(r"\b(?:from|join)\s+([A-Za-z_][\w.]*)", re.I)
_local = threading.local()


def _strip(sql: str) -> str:
    """주석과 문자열 리터럴을 지운 SQL (검사용)."""
    sql = re.sub(r"--[^\n]*|/\*.*?\*/", " ", sql, flags=re.S)
    return re.sub(r"'(?:[^']|'')*'", "''", sql)


def check_sql(sql: str) -> str:
    s = _strip(sql).strip().rstrip(";").strip()
    if not re.match(r"^(select|with)\b", s, re.I):
        raise ValueError("SELECT(또는 WITH) 한 문장만 실행할 수 있습니다.")
    if ";" in s:
        raise ValueError("한 번에 한 문장만 실행할 수 있습니다.")
    if _BLOCKED.search(s) or _FUNCS.search(s):
        raise ValueError("허용되지 않는 명령 · 함수가 있습니다.")
    ctes = {m.lower() for m in re.findall(r"\b([A-Za-z_]\w*)\s+as\s*\(", s, re.I)}
    for name in _FROM.findall(s):
        n = name.split(".")[-1].lower()
        if n not in ALLOWED and n not in ctes:
            raise ValueError(f"허용되지 않은 테이블입니다: {name} (조회 가능: {VIEW})")
    return sql.strip().rstrip(";")


def _con() -> duckdb.DuckDBPyConnection:
    if not getattr(_local, "con", None):
        if not DB_PATH.exists():
            raise SystemExit("data/shop.duckdb 가 없습니다. 먼저 `python data/make_data.py` 를 실행하세요.")
        _local.con = duckdb.connect(str(DB_PATH), read_only=True)
    return _local.con


def _plain(v):
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()
    if isinstance(v, decimal.Decimal):
        return float(v)
    return v


def run_sql(sql: str) -> dict:
    sql = check_sql(sql)
    cur = _con().execute(sql)
    cols = [d[0] for d in cur.description]
    rows = cur.fetchmany(MAX_ROWS + 1)
    out = {"columns": cols, "rows": [[_plain(v) for v in r] for r in rows[:MAX_ROWS]]}
    if len(rows) > MAX_ROWS:
        out["truncated"] = f"{MAX_ROWS}행까지만 돌려줌. 조건을 좁히거나 집계하세요."
    return out


def latest_date() -> str:
    return str(_con().execute(f"SELECT max(order_date) FROM {VIEW}").fetchone()[0])


def distinct_values(column: str, limit: int = 50) -> list:
    dims = {d["name"] for d in view_def()["dimensions"]}
    if column not in dims:
        raise ValueError(f"차원 컬럼만 볼 수 있습니다: {sorted(dims)}")
    rows = _con().execute(f"SELECT DISTINCT {column} FROM {VIEW} ORDER BY 1 LIMIT {int(limit)}").fetchall()
    return [_plain(r[0]) for r in rows]


def view_def() -> dict:
    return yaml.safe_load((DATA / f"{VIEW}.yaml").read_text(encoding="utf-8"))


def view_text(with_expr: bool = True) -> str:
    """뷰 정의를 사람이 읽는 글로. with_expr=False 면 식을 뺀 요약(b2 SQL 노드용)."""
    y = view_def()
    lines = [f"## 지표 뷰 `{VIEW}` 정의", f"- 설명: {y['comment']}", f"- 공통 필터: {y['filter']}", "", "### dimensions"]
    for d in y["dimensions"]:
        lines.append(f"- `{d['name']}` ({d['display_name']}): {d['comment']} | 동의어: {', '.join(d['synonyms'])}")
    lines += ["", "### measures"]
    for m in y["measures"]:
        expr = f" | 식: `{m['expr']}`" if with_expr else ""
        lines.append(f"- `{m['name']}` ({m['display_name']}): {m['comment']}{expr} | 동의어: {', '.join(m['synonyms'])}")
    return "\n".join(lines)


def dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)
