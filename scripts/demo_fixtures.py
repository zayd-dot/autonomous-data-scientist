"""SQL and Python used by the hand-authored demo cassette (see make_demo_cassette.py).

Every query here was executed against the seeded warehouse; the narrative in the
cassette quotes their real outputs."""

SQL = {
"t1": """SELECT date_trunc('month', o.order_date) AS month, SUM(i.quantity * i.unit_price) AS revenue
FROM order_items i JOIN orders o ON o.order_id = i.order_id
GROUP BY 1 ORDER BY 1""",
"t2": """WITH h AS (
  SELECT
    SUM(CASE WHEN o.order_date >= DATE '2024-01-01' AND o.order_date < DATE '2024-07-01' THEN i.quantity * i.unit_price END) AS h1_2024,
    SUM(CASE WHEN o.order_date >= DATE '2024-07-01' AND o.order_date < DATE '2025-01-01' THEN i.quantity * i.unit_price END) AS h2_2024,
    SUM(CASE WHEN o.order_date >= DATE '2025-01-01' AND o.order_date < DATE '2025-07-01' THEN i.quantity * i.unit_price END) AS h1_2025,
    SUM(CASE WHEN o.order_date >= DATE '2025-07-01' THEN i.quantity * i.unit_price END) AS h2_2025
  FROM order_items i JOIN orders o ON o.order_id = i.order_id)
SELECT h1_2025, h2_2025, h2_2024,
  h2_2025 - h1_2025 AS hoh_change,
  ROUND(CAST(100.0 * (h2_2025 - h1_2025) / h1_2025 AS NUMERIC), 1) AS hoh_change_pct,
  ROUND(CAST(100.0 * (h2_2025 - h2_2024) / h2_2024 AS NUMERIC), 1) AS yoy_change_pct,
  ROUND(CAST(100.0 * (h1_2025 - h1_2024) / h1_2024 AS NUMERIC), 1) AS h1_yoy_change_pct
FROM h""",
"t3": """WITH r AS (
  SELECT rg.region_name, c.segment,
    SUM(CASE WHEN o.order_date < DATE '2025-07-01' THEN i.quantity * i.unit_price ELSE 0 END) AS h1_revenue,
    SUM(CASE WHEN o.order_date >= DATE '2025-07-01' THEN i.quantity * i.unit_price ELSE 0 END) AS h2_revenue
  FROM order_items i
  JOIN orders o ON o.order_id = i.order_id
  JOIN customers c ON c.customer_id = o.customer_id
  JOIN regions rg ON rg.region_id = c.region_id
  WHERE o.order_date >= DATE '2025-01-01'
  GROUP BY rg.region_name, c.segment)
SELECT region_name || ' · ' || segment AS region_segment, region_name, segment, h1_revenue, h2_revenue,
  h2_revenue - h1_revenue AS revenue_change,
  ROUND(CAST(100.0 * (h2_revenue - h1_revenue) / h1_revenue AS NUMERIC), 1) AS change_pct
FROM r ORDER BY revenue_change""",
"t4_bad": """SELECT p.category,
  SUM(CASE WHEN o.order_date < DATE '2025-07-01' THEN i.quantity END) AS h1_units,
  AVG(p.list_price) AS avg_price
FROM order_items i JOIN orders o ON o.order_id = i.order_id JOIN products p ON p.product_id = i.product_id
WHERE o.order_date >= DATE '2025-01-01' GROUP BY 1""",
"t4": """WITH r AS (
  SELECT p.category,
    SUM(CASE WHEN o.order_date < DATE '2025-07-01' THEN i.quantity * i.unit_price ELSE 0 END) AS h1_revenue,
    SUM(CASE WHEN o.order_date >= DATE '2025-07-01' THEN i.quantity * i.unit_price ELSE 0 END) AS h2_revenue,
    SUM(CASE WHEN o.order_date < DATE '2025-07-01' THEN i.quantity ELSE 0 END) AS h1_units,
    SUM(CASE WHEN o.order_date >= DATE '2025-07-01' THEN i.quantity ELSE 0 END) AS h2_units
  FROM order_items i
  JOIN orders o ON o.order_id = i.order_id
  JOIN products p ON p.product_id = i.product_id
  WHERE o.order_date >= DATE '2025-01-01'
  GROUP BY p.category)
SELECT category, h1_revenue, h2_revenue, h1_units, h2_units,
  ROUND(CAST(h1_revenue / h1_units AS NUMERIC), 2) AS h1_avg_unit_price,
  ROUND(CAST(h2_revenue / h2_units AS NUMERIC), 2) AS h2_avg_unit_price,
  h2_revenue - h1_revenue AS revenue_change,
  ROUND(CAST(100.0 * (h2_units - h1_units) / h1_units AS NUMERIC), 1) AS units_change_pct,
  ROUND(CAST(100.0 * ((h2_revenue / h2_units) / (h1_revenue / h1_units) - 1) AS NUMERIC), 1) AS price_change_pct
FROM r ORDER BY revenue_change""",
"t5": """WITH ord AS (
  SELECT o.order_id, o.channel, o.order_date >= DATE '2025-07-01' AS is_h2, SUM(i.quantity * i.unit_price) AS rev
  FROM orders o JOIN order_items i ON i.order_id = o.order_id
  WHERE o.order_date >= DATE '2025-01-01'
  GROUP BY o.order_id, o.channel, o.order_date),
ch AS (
  SELECT channel,
    COUNT(*) FILTER (WHERE NOT is_h2) AS h1_orders,
    COUNT(*) FILTER (WHERE is_h2) AS h2_orders,
    SUM(rev) FILTER (WHERE NOT is_h2) AS h1_revenue,
    SUM(rev) FILTER (WHERE is_h2) AS h2_revenue
  FROM ord GROUP BY channel)
SELECT channel, h1_orders, h2_orders, h1_revenue, h2_revenue,
  h2_revenue - h1_revenue AS revenue_change,
  ROUND(CAST(100.0 * (h2_orders - h1_orders) / h1_orders AS NUMERIC), 1) AS orders_change_pct
FROM ch ORDER BY revenue_change""",
"t6": """WITH pr AS (
  SELECT date_trunc('month', o.order_date) AS month, SUM(i.quantity * i.unit_price) AS partner_revenue
  FROM orders o JOIN order_items i ON i.order_id = o.order_id
  WHERE o.channel = 'Partner' GROUP BY 1)
SELECT m.month, m.spend AS partner_spend, pr.partner_revenue
FROM marketing_spend m JOIN pr ON pr.month = m.month
WHERE m.channel = 'Partner' ORDER BY m.month""",
"t7": """WITH act AS (
  SELECT o.customer_id,
    SUM(CASE WHEN o.order_date >= DATE '2025-01-01' AND o.order_date < DATE '2025-07-01' THEN i.quantity * i.unit_price ELSE 0 END) AS h1_revenue,
    COUNT(*) FILTER (WHERE o.order_date >= DATE '2025-07-01') AS h2_lines
  FROM orders o JOIN order_items i ON i.order_id = o.order_id GROUP BY 1)
SELECT c.customer_id, c.company_name, c.contact_name, c.email, a.h1_revenue
FROM act a JOIN customers c ON c.customer_id = a.customer_id JOIN regions rg ON rg.region_id = c.region_id
WHERE rg.region_name = 'EMEA' AND c.segment = 'Enterprise' AND a.h1_revenue > 0 AND a.h2_lines = 0
ORDER BY a.h1_revenue DESC""",
"t13": """WITH act AS (
  SELECT o.customer_id,
    SUM(CASE WHEN o.order_date >= DATE '2025-01-01' AND o.order_date < DATE '2025-07-01' THEN i.quantity * i.unit_price ELSE 0 END) AS h1_revenue,
    SUM(CASE WHEN o.order_date >= DATE '2025-07-01' THEN i.quantity * i.unit_price ELSE 0 END) AS h2_revenue
  FROM orders o JOIN order_items i ON i.order_id = o.order_id GROUP BY o.customer_id),
seg AS (
  SELECT rg.region_name, c.segment,
    COUNT(*) FILTER (WHERE a.h1_revenue > 0) AS h1_active_accounts,
    COUNT(*) FILTER (WHERE a.h1_revenue > 0 AND a.h2_revenue = 0) AS churned_accounts,
    SUM(a.h1_revenue) FILTER (WHERE a.h1_revenue > 0 AND a.h2_revenue = 0) AS h1_revenue_of_churned
  FROM act a JOIN customers c ON c.customer_id = a.customer_id JOIN regions rg ON rg.region_id = c.region_id
  WHERE c.segment = 'Enterprise'
  GROUP BY rg.region_name, c.segment)
SELECT region_name, segment, h1_active_accounts, churned_accounts,
  ROUND(CAST(100.0 * churned_accounts / h1_active_accounts AS NUMERIC), 1) AS churn_rate_pct,
  h1_revenue_of_churned
FROM seg ORDER BY churn_rate_pct DESC""",
}

PY = {
"t8": '''from scipy import stats

d = dfs["t6"].copy()
d["month"] = pd.to_datetime(d["month"])
d = d.sort_values("month")
r, p = stats.pearsonr(d["partner_spend"], d["partner_revenue"])
# both series trend upward over time; correlate month-over-month changes to remove the shared trend
dd = d[["partner_spend", "partner_revenue"]].diff().dropna()
r_diff, p_diff = stats.pearsonr(dd["partner_spend"], dd["partner_revenue"])
fit = stats.linregress(d["partner_spend"], d["partner_revenue"])
h1 = d[(d["month"] >= "2025-01-01") & (d["month"] < "2025-07-01")]
h2 = d[d["month"] >= "2025-07-01"]
result = {
    "n_months": int(len(d)),
    "pearson_r_levels": round(float(r), 3),
    "p_value_levels": float(f"{p:.2g}"),
    "pearson_r_month_over_month": round(float(r_diff), 3),
    "p_value_month_over_month": float(f"{p_diff:.2g}"),
    "partner_revenue_per_spend_dollar": round(float(fit.slope), 2),
    "avg_monthly_spend_h1_2025": round(float(h1["partner_spend"].mean()), 0),
    "avg_monthly_spend_h2_2025": round(float(h2["partner_spend"].mean()), 0),
    "spend_change_pct": round(100 * (h2["partner_spend"].mean() / h1["partner_spend"].mean() - 1), 1),
}''',
"t9": '''d = dfs["t4"].copy()
# additive price/volume decomposition of the H1->H2 revenue change per category
d["volume_effect"] = (d["h2_units"] - d["h1_units"]) * d["h1_avg_unit_price"]
d["price_effect"] = (d["h2_avg_unit_price"] - d["h1_avg_unit_price"]) * d["h2_units"]
d["mix_residual"] = d["revenue_change"] - d["volume_effect"] - d["price_effect"]
result = d[["category", "revenue_change", "volume_effect", "price_effect", "mix_residual"]].round(0)
result = result.sort_values("revenue_change").reset_index(drop=True)''',
}
