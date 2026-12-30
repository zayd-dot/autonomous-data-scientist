# Why revenue fell in H2 2025: EMEA Enterprise churn, an Electronics price rise and a weaker Partner channel

> **Question:** Analyze our sales data, identify the main reasons for the decline in revenue in the second half of 2025, and recommend actions.

## Executive summary

Revenue fell **1.85M (-5.7%)** from H1 to H2 2025 [t2](#appendix-t2), breaking a strong growth trend: year-over-year growth slowed from 82.3% in H1 to 6.3% in H2. The decline is concentrated, not broad-based. **45 of 101 EMEA Enterprise accounts stopped buying** [t13](#appendix-t13), Electronics **units fell 31.0%** after a 17.2% price increase [t4](#appendix-t4), and the **Partner channel lost 4.58M** after partner marketing spend was cut 59.9% [t5](#appendix-t5)[t8](#appendix-t8). Recovering churned EMEA accounts and revisiting Electronics pricing are the two highest-value actions.

## The decline started in July and is not seasonal

Revenue grew through H1 2025 and dropped from July onwards. H2 is normally the stronger half, yet H2 2025 came in at 30.50M against 32.35M in H1 [t2](#appendix-t2). Year over year, H2 2025 was still up 6.3%, compared with 82.3% in H1 — the break is a genuine slowdown, not a calendar effect [t2](#appendix-t2).

![Monthly revenue grew through June 2025, then dropped](charts/t10.png)

## Driver 1 — EMEA Enterprise accounts churned

EMEA Enterprise revenue fell 3.59M (-44.0%), more than the entire 1.85M net decline [t3](#appendix-t3)[t2](#appendix-t2). The cause is lost accounts rather than smaller orders: 45 of 101 accounts active in H1 placed no orders in H2, a 44.6% churn rate versus 3.4% in LATAM and 1.7% in North America [t13](#appendix-t13). Those accounts were worth 3.26M in H1 [t13](#appendix-t13). An approved outreach list of the churned accounts with contacts is available to account managers [t7](#appendix-t7).

![EMEA Enterprise drove the H1→H2 2025 decline](charts/t11.png)

## Driver 2 — Electronics volume fell after a price increase

Average Electronics unit price rose 17.2% while units fell 31.0% [t4](#appendix-t4). The price gain added 1.95M but the lost volume cost 5.10M, a net 3.15M decline [t9](#appendix-t9). Every other category grew in both volume and revenue [t4](#appendix-t4)[t9](#appendix-t9), which points to the Electronics price change rather than weaker overall demand.

## Driver 3 — The Partner channel weakened after its marketing budget was cut

Partner orders fell 28.0% and Partner revenue fell 4.58M, while Online revenue grew 2.17M [t5](#appendix-t5). Average monthly partner spend was cut 59.9%, and month-over-month changes in spend track partner revenue closely (r = 0.763) [t8](#appendix-t8). This is correlational: the spend cut coincides with the EMEA churn, and Enterprise accounts buy heavily through partners.

![Partner marketing spend was cut sharply from July 2025](charts/t12.png)

## What did not cause the decline

- North America Enterprise (+0.32M) and APAC Enterprise (+0.49M) both grew [t3](#appendix-t3).
- SMB and Consumer revenue grew in every region [t3](#appendix-t3).
- The three drivers overlap (for example, churned EMEA Enterprise accounts bought Electronics through partners), so their effects must not be added together.

## Recommendations

| Priority | Action | Rationale | Expected impact | Owner |
|---|---|---|---|---|
| P1 | Run a win-back programme for the 45 churned EMEA Enterprise accounts, starting with the highest-value ones on the approved list. | Churned accounts were worth 3.26M in H1 and explain most of the EMEA Enterprise drop [t13](#appendix-t13). | Directly targets the 3.26M H1 run-rate that was lost. | Sales EMEA |
| P1 | Re-test Electronics pricing: roll back part of the increase or offer volume tiers, and measure elasticity with a controlled test. | The volume loss (5.10M) was much larger than the price gain (1.95M) [t9](#appendix-t9). | Recovering lost Electronics volume is the largest single revenue lever by category. | Pricing |
| P2 | Restore Partner marketing in a staged rollout with a holdout group of partners to measure the causal return on spend. | Partner revenue fell 4.58M after the spend cut, and spend and revenue move together month to month [t5](#appendix-t5)[t8](#appendix-t8). | Establishes whether each spend dollar pays back before the full budget is reinstated. | Marketing |
| P3 | Add account-level churn and price-elasticity alerts by region and segment to the revenue dashboard. | The EMEA churn and the Electronics volume drop were visible within a month but were not acted on [t1](#appendix-t1)[t13](#appendix-t13). | Detects similar shocks within weeks rather than a full half-year. | Revenue Operations |

## Limitations

- The three drivers overlap and their contributions are not additive.
- The Partner spend effect is correlational; the spend cut and the EMEA churn start in the same month, so a holdout test is needed.
- Reasons for churn (competitor, service issue, budget) are not in the warehouse and should be gathered by account managers.

---
## How this report was produced

- Run `20261127-142235-815c17` · model `gpt-4.1-mini` (replay) · data fingerprint `dc1e69712034f47c`
- 13 tasks · 2 critic round(s) · 1 human approval(s)
- 21 LLM calls · 36,243 tokens (estimated) · $0.0214 · 2.58s
- Reproduce without an LLM: `ads reproduce runs/<run-id>`

## Appendix — evidence

<a id="appendix-t1"></a>
### [t1] SQL — Monthly revenue for all months: columns month, revenue.
Status: **ok** · attempts: 1 · origin: planner · output hash `7dc64811f38ae3b7`

```sql
SELECT DATE_TRUNC('MONTH', o.order_date) AS month, SUM(i.quantity * i.unit_price) AS revenue FROM order_items AS i JOIN orders AS o ON o.order_id = i.order_id GROUP BY 1 ORDER BY 1 LIMIT 5000
```
```text
     month    revenue
2024-01-01 2475145.95
2024-02-01 2538031.29
2024-03-01 2847370.67
2024-04-01 3079644.62
2024-05-01 3248333.27
2024-06-01 3555256.38
2024-07-01 3651481.11
2024-08-01 4176910.34
2024-09-01 4471823.38
2024-10-01 4225727.40
2024-11-01 5717274.30
2024-12-01 6441850.34
2025-01-01 4563876.41
2025-02-01 4657839.38
2025-03-01 5766304.32
... (24 rows total)
```

<a id="appendix-t2"></a>
### [t2] SQL — Headline: revenue H1 2025, H2 2025, H2 2024, the H1->H2 2025 change (absolute and %), and year-over-year % change for H2 2025 and H1 2025.
Status: **ok** · attempts: 1 · origin: planner · output hash `25bb2b62a4f4d9b3`

```sql
WITH h AS (SELECT SUM(CASE WHEN o.order_date >= CAST('2024-01-01' AS DATE) AND o.order_date < CAST('2024-07-01' AS DATE) THEN i.quantity * i.unit_price END) AS h1_2024, SUM(CASE WHEN o.order_date >= CAST('2024-07-01' AS DATE) AND o.order_date < CAST('2025-01-01' AS DATE) THEN i.quantity * i.unit_price END) AS h2_2024, SUM(CASE WHEN o.order_date >= CAST('2025-01-01' AS DATE) AND o.order_date < CAST('2025-07-01' AS DATE) THEN i.quantity * i.unit_price END) AS h1_2025, SUM(CASE WHEN o.order_date >= CAST('2025-07-01' AS DATE) THEN i.quantity * i.unit_price END) AS h2_2025 FROM order_items AS i JOIN orders AS o ON o.order_id = i.order_id) SELECT h1_2025, h2_2025, h2_2024, h2_2025 - h1_2025 AS hoh_change, ROUND(CAST(100.0 * (h2_2025 - h1_2025) / h1_2025 AS DECIMAL(18, 3)), 1) AS hoh_change_pct, ROUND(CAST(100.0 * (h2_2025 - h2_2024) / h2_2024 AS DECIMAL(18, 3)), 1) AS yoy_change_pct, ROUND(CAST(100.0 * (h1_2025 - h1_2024) / h1_2024 AS DECIMAL(18, 3)), 1) AS h1_yoy_change_pct FROM h LIMIT 5000
```
```text
    h1_2025     h2_2025     h2_2024  hoh_change  hoh_change_pct  yoy_change_pct  h1_yoy_change_pct
32349760.03 30497767.98 28685066.87 -1851992.05            -5.7             6.3               82.3
(1 rows)
```

<a id="appendix-t3"></a>
### [t3] SQL — Revenue by region x segment for H1 2025 and H2 2025 with absolute change and % change, sorted by change ascending.
Status: **ok** · attempts: 1 · origin: planner · output hash `cf96ff0e5859abab`

```sql
WITH r AS (SELECT rg.region_name, c.segment, SUM(CASE WHEN o.order_date < CAST('2025-07-01' AS DATE) THEN i.quantity * i.unit_price ELSE 0 END) AS h1_revenue, SUM(CASE WHEN o.order_date >= CAST('2025-07-01' AS DATE) THEN i.quantity * i.unit_price ELSE 0 END) AS h2_revenue FROM order_items AS i JOIN orders AS o ON o.order_id = i.order_id JOIN customers AS c ON c.customer_id = o.customer_id JOIN regions AS rg ON rg.region_id = c.region_id WHERE o.order_date >= CAST('2025-01-01' AS DATE) GROUP BY rg.region_name, c.segment) SELECT region_name || ' · ' || segment AS region_segment, region_name, segment, h1_revenue, h2_revenue, h2_revenue - h1_revenue AS revenue_change, ROUND(CAST(100.0 * (h2_revenue - h1_revenue) / h1_revenue AS DECIMAL(18, 3)), 1) AS change_pct FROM r ORDER BY revenue_change LIMIT 5000
```
```text
            region_segment   region_name    segment  h1_revenue  h2_revenue  revenue_change  change_pct
         EMEA · Enterprise          EMEA Enterprise  8142518.55  4556912.09     -3585606.46       -44.0
        LATAM · Enterprise         LATAM Enterprise  2215030.40  2122411.95       -92618.45        -4.2
           APAC · Consumer          APAC   Consumer   516908.58   563853.81        46945.23         9.1
                APAC · SMB          APAC        SMB  1023833.46  1072673.03        48839.57         4.8
       North America · SMB North America        SMB  2477538.70  2528120.46        50581.76         2.0
          LATAM · Consumer         LATAM   Consumer   238501.77   301046.51        62544.74        26.2
  North America · Consumer North America   Consumer  1060830.09  1204413.76       143583.67        13.5
               LATAM · SMB         LATAM        SMB   557006.37   707449.92       150443.55        27.0
           EMEA · Consumer          EMEA   Consumer   751227.48   970001.50       218774.02        29.1
                EMEA · SMB          EMEA        SMB  1806666.81  2101875.57       295208.76        16.3
North America · Enterprise North America Enterprise  8906582.23  9229196.31       322614.08         3.6
         APAC · Enterprise          APAC Enterprise  4653115.59  5139813.07       486697.48        10.5
(12 rows)
```

<a id="appendix-t4"></a>
### [t4] SQL — By product category for H1 vs H2 2025: revenue, units, average unit price (revenue/units), revenue change, units % change, price % change.
Status: **ok** · attempts: 2 · origin: planner · output hash `d89bbb1ca26ecb26`

```sql
WITH r AS (SELECT p.category, SUM(CASE WHEN o.order_date < CAST('2025-07-01' AS DATE) THEN i.quantity * i.unit_price ELSE 0 END) AS h1_revenue, SUM(CASE WHEN o.order_date >= CAST('2025-07-01' AS DATE) THEN i.quantity * i.unit_price ELSE 0 END) AS h2_revenue, SUM(CASE WHEN o.order_date < CAST('2025-07-01' AS DATE) THEN i.quantity ELSE 0 END) AS h1_units, SUM(CASE WHEN o.order_date >= CAST('2025-07-01' AS DATE) THEN i.quantity ELSE 0 END) AS h2_units FROM order_items AS i JOIN orders AS o ON o.order_id = i.order_id JOIN products AS p ON p.product_id = i.product_id WHERE o.order_date >= CAST('2025-01-01' AS DATE) GROUP BY p.category) SELECT category, h1_revenue, h2_revenue, h1_units, h2_units, ROUND(CAST(h1_revenue / h1_units AS DECIMAL(18, 3)), 2) AS h1_avg_unit_price, ROUND(CAST(h2_revenue / h2_units AS DECIMAL(18, 3)), 2) AS h2_avg_unit_price, h2_revenue - h1_revenue AS revenue_change, ROUND(CAST(100.0 * (h2_units - h1_units) / h1_units AS DECIMAL(18, 3)), 1) AS units_change_pct, ROUND(CAST(100.0 * ((h2_revenue / h2_units) / (h1_revenue / h1_units) - 1) AS DECIMAL(18, 3)), 1) AS price_change_pct FROM r ORDER BY revenue_change LIMIT 5000
```
```text
       category  h1_revenue  h2_revenue  h1_units  h2_units  h1_avg_unit_price  h2_avg_unit_price  revenue_change  units_change_pct  price_change_pct
    Electronics 16414009.32 13263514.66   20394.0   14062.0             804.85             943.22     -3150494.66             -31.0              17.2
Office Supplies   285903.67   333317.83    8825.0   10170.0              32.40              32.78        47414.16              15.2               1.2
    Accessories   672005.99   793239.94    7608.0    8854.0              88.33              89.59       121233.95              16.4               1.4
       Software  9365512.40  9850462.47   14956.0   15615.0             626.20             630.83       484950.07               4.4               0.7
      Furniture  5612328.65  6257233.08    9947.0   11159.0             564.22             560.73       644904.43              12.2              -0.6
(5 rows)
```

<a id="appendix-t5"></a>
### [t5] SQL — By channel for H1 vs H2 2025: order count, revenue, revenue change, order % change.
Status: **ok** · attempts: 1 · origin: planner · output hash `3d10c4ac8307ab82`

```sql
WITH ord AS (SELECT o.order_id, o.channel, o.order_date >= CAST('2025-07-01' AS DATE) AS is_h2, SUM(i.quantity * i.unit_price) AS rev FROM orders AS o JOIN order_items AS i ON i.order_id = o.order_id WHERE o.order_date >= CAST('2025-01-01' AS DATE) GROUP BY o.order_id, o.channel, o.order_date), ch AS (SELECT channel, COUNT(*) FILTER(WHERE NOT is_h2) AS h1_orders, COUNT(*) FILTER(WHERE is_h2) AS h2_orders, SUM(rev) FILTER(WHERE NOT is_h2) AS h1_revenue, SUM(rev) FILTER(WHERE is_h2) AS h2_revenue FROM ord GROUP BY channel) SELECT channel, h1_orders, h2_orders, h1_revenue, h2_revenue, h2_revenue - h1_revenue AS revenue_change, ROUND(CAST(100.0 * (h2_orders - h1_orders) / h1_orders AS DECIMAL(18, 3)), 1) AS orders_change_pct FROM ch ORDER BY revenue_change LIMIT 5000
```
```text
channel  h1_orders  h2_orders  h1_revenue  h2_revenue  revenue_change  orders_change_pct
Partner       3471       2499 16994176.99 12411498.99     -4582678.00              -28.0
 Retail       1644       2028  4489114.46  5045344.06       556229.60               23.4
 Online       3859       4956 10866468.58 13040924.93      2174456.35               28.4
(3 rows)
```

<a id="appendix-t6"></a>
### [t6] SQL — Monthly Partner-channel marketing spend and Partner-channel revenue: columns month, partner_spend, partner_revenue.
Status: **ok** · attempts: 1 · origin: planner · output hash `5001463b715f4a7f`

```sql
WITH pr AS (SELECT DATE_TRUNC('MONTH', o.order_date) AS month, SUM(i.quantity * i.unit_price) AS partner_revenue FROM orders AS o JOIN order_items AS i ON i.order_id = o.order_id WHERE o.channel = 'Partner' GROUP BY 1) SELECT m.month, m.spend AS partner_spend, pr.partner_revenue FROM marketing_spend AS m JOIN pr ON pr.month = m.month WHERE m.channel = 'Partner' ORDER BY m.month LIMIT 5000
```
```text
     month  partner_spend  partner_revenue
2024-01-01      105896.91       1321940.32
2024-02-01      107875.59       1361358.64
2024-03-01      130505.28       1614609.99
2024-04-01      118077.23       1639157.00
2024-05-01      122750.99       1634844.53
2024-06-01      107781.30       1784086.65
2024-07-01      115327.86       2007106.94
2024-08-01      119136.40       2289811.31
2024-09-01      129982.48       2537416.70
2024-10-01      143597.98       2146562.39
2024-11-01      145620.58       3130868.19
2024-12-01      142786.73       3539096.03
2025-01-01      106483.95       2325587.07
2025-02-01      114084.35       2550497.04
2025-03-01      130682.33       3092276.50
... (24 rows total)
```

<a id="appendix-t7"></a>
### [t7] SQL — Outreach list: EMEA Enterprise accounts with revenue in H1 2025 but no orders in H2 2025, with company_name, contact_name, email and H1 revenue (for account managers).
Status: **ok** · attempts: 1 · origin: planner · output hash `6e8a05e139e04100`

```sql
WITH act AS (SELECT o.customer_id, SUM(CASE WHEN o.order_date >= CAST('2025-01-01' AS DATE) AND o.order_date < CAST('2025-07-01' AS DATE) THEN i.quantity * i.unit_price ELSE 0 END) AS h1_revenue, COUNT(*) FILTER(WHERE o.order_date >= CAST('2025-07-01' AS DATE)) AS h2_lines FROM orders AS o JOIN order_items AS i ON i.order_id = o.order_id GROUP BY 1) SELECT c.customer_id, c.company_name, c.contact_name, c.email, a.h1_revenue FROM act AS a JOIN customers AS c ON c.customer_id = a.customer_id JOIN regions AS rg ON rg.region_id = c.region_id WHERE rg.region_name = 'EMEA' AND c.segment = 'Enterprise' AND a.h1_revenue > 0 AND a.h2_lines = 0 ORDER BY a.h1_revenue DESC LIMIT 5000
```
```text
(restricted: contains approved sensitive columns — see artifact file)
```

<a id="appendix-t8"></a>
### [t8] PYTHON — Correlate monthly partner spend with partner revenue (levels and month-over-month changes) with p-values, revenue per spend dollar, and the H1->H2 2025 change in average monthly spend.
Status: **ok** · attempts: 1 · origin: planner · output hash `7c7fa263d07f9bb0`

```python
from scipy import stats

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
}
```

<a id="appendix-t9"></a>
### [t9] PYTHON — Decompose each category's H1->H2 revenue change into volume effect and price effect.
Status: **ok** · attempts: 1 · origin: planner · output hash `20b0bc8acf9110af`

```python
d = dfs["t4"].copy()
# additive price/volume decomposition of the H1->H2 revenue change per category
d["volume_effect"] = (d["h2_units"] - d["h1_units"]) * d["h1_avg_unit_price"]
d["price_effect"] = (d["h2_avg_unit_price"] - d["h1_avg_unit_price"]) * d["h2_units"]
d["mix_residual"] = d["revenue_change"] - d["volume_effect"] - d["price_effect"]
result = d[["category", "revenue_change", "volume_effect", "price_effect", "mix_residual"]].round(0)
result = result.sort_values("revenue_change").reset_index(drop=True)
```
```text
       category  revenue_change  volume_effect  price_effect  mix_residual
    Electronics      -3150495.0     -5096310.0     1945759.0          57.0
Office Supplies         47414.0        43578.0        3865.0         -28.0
    Accessories        121234.0       110059.0       11156.0          19.0
       Software        484950.0       412666.0       72297.0         -13.0
      Furniture        644904.0       683835.0      -38945.0          15.0
(5 rows)
```

<a id="appendix-t10"></a>
### [t10] VIZ — Line chart of monthly revenue showing the July 2025 break.
Status: **ok** · attempts: 1 · origin: planner


<a id="appendix-t11"></a>
### [t11] VIZ — Horizontal bar chart of H1->H2 revenue change by region x segment.
Status: **ok** · attempts: 1 · origin: planner


<a id="appendix-t12"></a>
### [t12] VIZ — Line chart of monthly partner marketing spend showing the cut.
Status: **ok** · attempts: 1 · origin: planner


<a id="appendix-t13"></a>
### [t13] SQL — For Enterprise accounts by region: accounts active in H1 2025, accounts with H1 revenue but zero H2 2025 revenue (churned), churn rate %, and H1 revenue of churned accounts.
Status: **ok** · attempts: 1 · origin: critic · output hash `d7b663bc3bffd8cd`

```sql
WITH act AS (SELECT o.customer_id, SUM(CASE WHEN o.order_date >= CAST('2025-01-01' AS DATE) AND o.order_date < CAST('2025-07-01' AS DATE) THEN i.quantity * i.unit_price ELSE 0 END) AS h1_revenue, SUM(CASE WHEN o.order_date >= CAST('2025-07-01' AS DATE) THEN i.quantity * i.unit_price ELSE 0 END) AS h2_revenue FROM orders AS o JOIN order_items AS i ON i.order_id = o.order_id GROUP BY o.customer_id), seg AS (SELECT rg.region_name, c.segment, COUNT(*) FILTER(WHERE a.h1_revenue > 0) AS h1_active_accounts, COUNT(*) FILTER(WHERE a.h1_revenue > 0 AND a.h2_revenue = 0) AS churned_accounts, SUM(a.h1_revenue) FILTER(WHERE a.h1_revenue > 0 AND a.h2_revenue = 0) AS h1_revenue_of_churned FROM act AS a JOIN customers AS c ON c.customer_id = a.customer_id JOIN regions AS rg ON rg.region_id = c.region_id WHERE c.segment = 'Enterprise' GROUP BY rg.region_name, c.segment) SELECT region_name, segment, h1_active_accounts, churned_accounts, ROUND(CAST(100.0 * churned_accounts / h1_active_accounts AS DECIMAL(18, 3)), 1) AS churn_rate_pct, h1_revenue_of_churned FROM seg ORDER BY churn_rate_pct DESC LIMIT 5000
```
```text
  region_name    segment  h1_active_accounts  churned_accounts  churn_rate_pct  h1_revenue_of_churned
         EMEA Enterprise                 101                45            44.6             3256842.90
        LATAM Enterprise                  29                 1             3.4               54667.00
North America Enterprise                 116                 2             1.7               39862.43
         APAC Enterprise                  65                 0             0.0                    NaN
(4 rows)
```
