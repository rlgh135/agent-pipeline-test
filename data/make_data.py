"""가상 쇼핑몰 데이터 생성기 — DuckDB 파일 하나(data/shop.duckdb)를 만든다.

  python data/make_data.py            # 2024-01-01 ~ 2025-06-20, 시드 고정

모든 값은 무작위로 만든 가상 데이터다.

테이블
  shop_daily    일 × 지역 × 채널 × 디바이스 × 입점사 단위의 원천 집계(주문 · 방문 지표가 한 줄에 같이 있다)
  shop_metrics  분석용 지표 뷰. 테스트 입점사를 빼고, 순매출 같은 파생 지표를 계산해 둔다
                (정의 설명은 data/shop_metrics.yaml)

일부러 넣어 둔 '이야기'
  - 가전 카테고리는 2025-05부터 가격이 약 20% 내려가고 수량은 약 15% 늘었다 → "수량은 늘었는데 매출은 왜 줄었나" 질문용
  - 데이터 최신일 기준 최근 3일은 잠정치(is_estimated)다
  - 테스트 입점사(S900)가 섞여 있다 → 지표 뷰에서 빠진다
"""
from __future__ import annotations

import sys
from pathlib import Path

import duckdb

HERE = Path(__file__).resolve().parent
DB = HERE / "shop.duckdb"
START, END = "2024-01-01", "2025-06-20"

REGIONS = [("수도권", 1.6), ("영남", 1.0), ("호남", 0.6), ("충청", 0.5), ("강원제주", 0.3)]
CHANNELS = [("자사몰", 1.0), ("오픈마켓", 1.3), ("라이브커머스", 0.4)]
DEVICES = [("모바일", 1.5), ("PC", 0.7)]
# (입점사 ID, 입점사 이름, 브랜드, 카테고리, 인기도, 평균 단가)
SELLERS = [
    ("S001", "입점사01", "브랜드A", "가전", 1.2, 320000), ("S002", "입점사02", "브랜드B", "가전", 0.8, 180000),
    ("S003", "입점사03", "브랜드C", "패션", 1.5, 45000), ("S004", "입점사04", "브랜드C", "패션", 1.0, 62000),
    ("S005", "입점사05", "브랜드D", "식품", 1.8, 18000), ("S006", "입점사06", "브랜드E", "식품", 1.1, 24000),
    ("S007", "입점사07", "브랜드F", "생활", 1.3, 21000), ("S008", "입점사08", "브랜드G", "생활", 0.7, 35000),
    ("S009", "입점사09", "브랜드H", "뷰티", 1.4, 28000), ("S010", "입점사10", "브랜드H", "뷰티", 0.9, 41000),
    ("S011", "입점사11", "브랜드I", "가전", 0.6, 520000), ("S012", "입점사12", "브랜드J", "패션", 0.5, 98000),
    ("S900", "테스트 입점사", "테스트", "생활", 0.2, 1000),
]


def values(rows) -> str:
    return ", ".join("(" + ", ".join(repr(v) for v in r) + ")" for r in rows)


def build(path: Path = DB) -> None:
    if path.exists():
        path.unlink()
    con = duckdb.connect(str(path))
    con.execute("SET threads = 1")          # 난수 재현성
    con.execute("SELECT setseed(0.42)")
    con.execute(f"CREATE TEMP TABLE r(region VARCHAR, w DOUBLE); INSERT INTO r VALUES {values(REGIONS)}")
    con.execute(f"CREATE TEMP TABLE c(channel VARCHAR, w DOUBLE); INSERT INTO c VALUES {values(CHANNELS)}")
    con.execute(f"CREATE TEMP TABLE d(device VARCHAR, w DOUBLE); INSERT INTO d VALUES {values(DEVICES)}")
    con.execute("CREATE TEMP TABLE s(seller_id VARCHAR, seller_name VARCHAR, brand VARCHAR, category VARCHAR, "
                f"pop DOUBLE, price DOUBLE); INSERT INTO s VALUES {values(SELLERS)}")
    con.execute(f"""
        CREATE TEMP TABLE base AS
        SELECT CAST(g AS DATE) AS dt, r.region, c.channel, d.device, s.*,
               r.w * c.w * d.w * s.pop
                 * (1 + 0.15 * sin(2 * pi() * dayofyear(g) / 365.0))           -- 계절성
                 * (CASE WHEN dayofweek(g) IN (0, 6) THEN 1.2 ELSE 1.0 END)    -- 주말
                 * (1 + 0.0004 * datediff('day', DATE '{START}', CAST(g AS DATE)))   -- 완만한 성장
                 AS demand,
               CASE WHEN s.category = '가전' AND g >= DATE '2025-05-01' THEN 0.8 ELSE 1.0 END AS price_k,
               CASE WHEN s.category = '가전' AND g >= DATE '2025-05-01' THEN 1.15 ELSE 1.0 END AS qty_k
        FROM generate_series(DATE '{START}', DATE '{END}', INTERVAL 1 DAY) t(g), r, c, d, s
    """)
    con.execute(f"""
        CREATE TABLE shop_daily AS
        WITH a AS (
          SELECT *, round(demand * 60 * (0.85 + 0.3 * random()))::INTEGER AS sessions FROM base
        ), b AS (
          SELECT *, round(sessions * (0.30 + 0.20 * random()))::INTEGER AS bounces,
                    round(sessions * (0.07 + 0.05 * random()))::INTEGER AS cart_adds FROM a
        ), o AS (
          SELECT *, round(cart_adds * (0.22 + 0.12 * random()) * qty_k)::INTEGER AS order_count FROM b
        ), q AS (
          SELECT *, (order_count * (1.0 + 0.6 * random()))::INTEGER AS quantity FROM o
        ), m AS (
          SELECT *, round(quantity * price * price_k * (0.92 + 0.16 * random()), 0) AS gross_amount FROM q
        )
        SELECT dt, region, channel, device, seller_id, seller_name, brand, category,
               sessions, bounces, cart_adds, order_count, quantity, gross_amount,
               round(gross_amount * (0.04 + 0.08 * random()), 0) AS discount_amount,
               round(gross_amount * (0.03 * random()), 0) AS cancel_amount,
               round(gross_amount * (0.04 * random()), 0) AS return_amount,
               seller_id = 'S900' AS is_test,
               dt > DATE '{END}' - INTERVAL 3 DAY AS is_estimated
        FROM m
    """)
    con.execute("""
        CREATE VIEW shop_metrics AS
        SELECT dt AS order_date, region, channel, device, seller_id, seller_name, brand, category,
               is_estimated,
               order_count, quantity, gross_amount, discount_amount, cancel_amount, return_amount,
               gross_amount - discount_amount - cancel_amount - return_amount AS net_revenue,
               sessions, bounces, cart_adds
        FROM shop_daily
        WHERE NOT is_test
    """)
    n = con.execute("SELECT count(*), min(order_date), max(order_date) FROM shop_metrics").fetchone()
    con.close()
    print(f"{path.name}: shop_metrics {n[0]:,}행, {n[1]} ~ {n[2]}")


if __name__ == "__main__":
    build(Path(sys.argv[1]) if len(sys.argv) > 1 else DB)
