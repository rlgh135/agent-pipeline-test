# SQL 틀 · 용어 사전 (원문)

## 0. SQL 틀 사용법
- 아래 틀 중 질문에 가장 가까운 것을 골라 `{중괄호}` 빈칸만 채운다.
- 틀에 없는 모양이 필요하면 가장 가까운 틀을 고쳐 쓴다.
- `{from}` `{to}` `{cmp_from}` `{cmp_to}`는 기간 계산 결과를 그대로 넣는다.
- `{metric_expr}`는 뷰 정의의 식(expr)이다. 예: `SUM(net_revenue)`.

### T01 기간 합계
```sql
SELECT {metric_expr} AS {metric}
FROM shop_metrics
WHERE order_date BETWEEN '{from}' AND '{to}'
```

### T02 기간 비교 (합계)
```sql
SELECT
  {metric_expr_cur} AS {metric}_cur,      -- 예: SUM(CASE WHEN order_date BETWEEN '{from}' AND '{to}' THEN net_revenue END)
  {metric_expr_cmp} AS {metric}_cmp       -- 예: SUM(CASE WHEN order_date BETWEEN '{cmp_from}' AND '{cmp_to}' THEN net_revenue END)
FROM shop_metrics
WHERE order_date BETWEEN '{from}' AND '{to}' OR order_date BETWEEN '{cmp_from}' AND '{cmp_to}'
```

### T03 차원별 + 합계
```sql
SELECT CASE WHEN GROUPING({dim}) = 1 THEN '합계' ELSE {dim} END AS {dim},
       {metric_expr} AS {metric}
FROM shop_metrics
WHERE order_date BETWEEN '{from}' AND '{to}'
GROUP BY ROLLUP({dim})
ORDER BY GROUPING({dim}) DESC, {metric} DESC
```

### T04 차원별 기간 비교 + 합계
```sql
SELECT CASE WHEN GROUPING({dim}) = 1 THEN '합계' ELSE {dim} END AS {dim},
       SUM(CASE WHEN order_date BETWEEN '{from}' AND '{to}' THEN {col} END) AS {metric}_cur,
       SUM(CASE WHEN order_date BETWEEN '{cmp_from}' AND '{cmp_to}' THEN {col} END) AS {metric}_cmp
FROM shop_metrics
WHERE order_date BETWEEN '{from}' AND '{to}' OR order_date BETWEEN '{cmp_from}' AND '{cmp_to}'
GROUP BY ROLLUP({dim})
ORDER BY GROUPING({dim}) DESC, {metric}_cur DESC
```

### T05 두 기준 교차 + 소계 + 합계
```sql
SELECT CASE WHEN GROUPING({dim1}) = 1 THEN '합계' ELSE {dim1} END AS {dim1},
       CASE WHEN GROUPING({dim2}) = 1 THEN '소계' ELSE {dim2} END AS {dim2},
       SUM(CASE WHEN order_date BETWEEN '{from}' AND '{to}' THEN {col} END) AS {metric}_cur,
       SUM(CASE WHEN order_date BETWEEN '{cmp_from}' AND '{cmp_to}' THEN {col} END) AS {metric}_cmp
FROM shop_metrics
WHERE order_date BETWEEN '{from}' AND '{to}' OR order_date BETWEEN '{cmp_from}' AND '{cmp_to}'
GROUP BY ROLLUP({dim1}, {dim2})
ORDER BY GROUPING({dim1}) DESC, {dim1}, GROUPING({dim2}) DESC, {metric}_cur DESC
```

### T06 상위 N + 전체 합계
```sql
WITH t AS (
  SELECT {dim}, {metric_expr} AS {metric}
  FROM shop_metrics
  WHERE order_date BETWEEN '{from}' AND '{to}'
  GROUP BY {dim}
)
SELECT {dim}, {metric}, {metric} / SUM({metric}) OVER () AS share
FROM t
ORDER BY {metric} DESC
LIMIT {n}
-- 전체 합계는 T01로 한 번 더 받거나, share 로 비중을 말한다
```

### T07 비율 지표 (분자 · 분모 함께)
```sql
SELECT CASE WHEN GROUPING({dim}) = 1 THEN '합계' ELSE {dim} END AS {dim},
       SUM({numerator}) AS numerator, SUM({denominator}) AS denominator,
       SUM({numerator}) / NULLIF(SUM({denominator}), 0) AS {metric}
FROM shop_metrics
WHERE order_date BETWEEN '{from}' AND '{to}'
GROUP BY ROLLUP({dim})
ORDER BY GROUPING({dim}) DESC, {metric} DESC
```

### T08 매출 요인 분해 (수량 · 평균 판매 단가)
```sql
SELECT CASE WHEN GROUPING({dim}) = 1 THEN '합계' ELSE {dim} END AS {dim},
       SUM(CASE WHEN order_date BETWEEN '{from}' AND '{to}' THEN net_revenue END) AS revenue_cur,
       SUM(CASE WHEN order_date BETWEEN '{cmp_from}' AND '{cmp_to}' THEN net_revenue END) AS revenue_cmp,
       SUM(CASE WHEN order_date BETWEEN '{from}' AND '{to}' THEN quantity END) AS qty_cur,
       SUM(CASE WHEN order_date BETWEEN '{cmp_from}' AND '{cmp_to}' THEN quantity END) AS qty_cmp,
       revenue_cur / NULLIF(qty_cur, 0) AS asp_cur,
       revenue_cmp / NULLIF(qty_cmp, 0) AS asp_cmp
FROM shop_metrics
WHERE order_date BETWEEN '{from}' AND '{to}' OR order_date BETWEEN '{cmp_from}' AND '{cmp_to}'
GROUP BY ROLLUP({dim})
ORDER BY GROUPING({dim}) DESC, revenue_cur DESC
```

### T09 데이터 일수 · 잠정치 확인
```sql
SELECT COUNT(DISTINCT order_date) AS data_days,
       COUNT(DISTINCT CASE WHEN is_estimated THEN order_date END) AS estimated_days
FROM shop_metrics
WHERE order_date BETWEEN '{from}' AND '{to}'
```

### T10 일별 추이
```sql
SELECT order_date, {metric_expr} AS {metric}
FROM shop_metrics
WHERE order_date BETWEEN '{from}' AND '{to}'
GROUP BY order_date
ORDER BY order_date
```

## 용어 사전
| 사용자 말 | 컬럼 · 식 |
|---|---|
| 매출, 순매출 | `SUM(net_revenue)` |
| 총매출, 거래액 | `SUM(gross_amount)` |
| 주문, 주문 수 | `SUM(order_count)` |
| 수량, 판매량 | `SUM(quantity)` |
| 단가, 객단가, ASP | `SUM(net_revenue) / NULLIF(SUM(quantity), 0)` |
| 방문, 세션, 유입 | `SUM(sessions)` |
| 이탈률 | `SUM(bounces) / NULLIF(SUM(sessions), 0)` |
| 전환율(세션 기준) | `SUM(order_count) / NULLIF(SUM(sessions), 0)` |
| 지역 | `region` |
| 채널, 판매처 | `channel` |
| 기기, 디바이스 | `device` |
| 카테고리, 제품군 | `category` |
