"""Build cassettes/sales_decline.json — a hand-authored replay fixture.

The cassette lets the whole multi-agent graph run offline and deterministically
(CI and demos without an API key). It deliberately exercises the
interesting paths:
  * SQL self-repair       – t4's first query uses a non-existent column.
  * Human-in-the-loop     – t7 reads PII (contact names / e-mails) -> approval.
  * Critic loop           – synthesis v1 contains a mentally computed number
                            ("194 %") and an unquantified churn claim; the critic
                            rejects it and requests follow-up task t13.
Real runs use a live model; record your own cassette with ADS_RECORD_CASSETTE=path.

    python scripts/make_demo_cassette.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from demo_fixtures import PY, SQL  # noqa: E402

QUESTION = ("Analyze our sales data, identify the main reasons for the decline in revenue "
            "in the second half of 2025, and recommend actions.")


def task(id_, agent, objective, inputs=(), hypothesis=""):
    return {"id": id_, "agent": agent, "objective": objective, "inputs": list(inputs), "hypothesis": hypothesis}


explore = {
    "observations": [
        "Grain: order_items is one row per order line; orders carries order_date and channel; customers carries segment and region_id.",
        "Coverage: orders span 2024-01-01 to 2025-12-31, so H1 vs H2 2025 and year-over-year comparisons are both possible.",
        "Join path: order_items -> orders (order_id) -> customers (customer_id) -> regions (region_id); order_items -> products (product_id).",
        "marketing_spend is monthly by channel and can be joined to monthly channel revenue.",
        "contact_name and email are sensitive and are not needed to explain the decline.",
    ],
    "metric_definition": "revenue = SUM(order_items.quantity * order_items.unit_price), dated by orders.order_date.",
    "hypotheses": [
        {"statement": "The decline is concentrated in one region or customer segment (e.g. lost accounts).",
         "how_to_test": "H1 vs H2 2025 revenue by region x segment; account-level churn counts."},
        {"statement": "A price change reduced volume in one product category.",
         "how_to_test": "Units, average unit price and revenue by category, H1 vs H2; price/volume decomposition."},
        {"statement": "A sales channel weakened, possibly due to reduced marketing support.",
         "how_to_test": "Orders and revenue by channel; correlate monthly partner spend with partner revenue."},
        {"statement": "The H1->H2 comparison is distorted by seasonality.",
         "how_to_test": "Monthly trend and year-over-year growth for H1 and H2."},
    ],
}

plan = {
    "restated_question": "Which factors explain the H1->H2 2025 revenue decline, how large is each, and what should we do?",
    "tasks": [
        task("t1", "sql", "Monthly revenue for all months: columns month, revenue.", hypothesis="seasonality"),
        task("t2", "sql", "Headline: revenue H1 2025, H2 2025, H2 2024, the H1->H2 2025 change (absolute and %), and year-over-year % change for H2 2025 and H1 2025."),
        task("t3", "sql", "Revenue by region x segment for H1 2025 and H2 2025 with absolute change and % change, sorted by change ascending.", hypothesis="region/segment concentration"),
        task("t4", "sql", "By product category for H1 vs H2 2025: revenue, units, average unit price (revenue/units), revenue change, units % change, price % change.", hypothesis="price change reduced volume"),
        task("t5", "sql", "By channel for H1 vs H2 2025: order count, revenue, revenue change, order % change.", hypothesis="channel weakness"),
        task("t6", "sql", "Monthly Partner-channel marketing spend and Partner-channel revenue: columns month, partner_spend, partner_revenue.", hypothesis="channel weakness"),
        task("t7", "sql", "Outreach list: EMEA Enterprise accounts with revenue in H1 2025 but no orders in H2 2025, with company_name, contact_name, email and H1 revenue (for account managers).", hypothesis="region/segment concentration"),
        task("t8", "python", "Correlate monthly partner spend with partner revenue (levels and month-over-month changes) with p-values, revenue per spend dollar, and the H1->H2 2025 change in average monthly spend.", ["t6"], "channel weakness"),
        task("t9", "python", "Decompose each category's H1->H2 revenue change into volume effect and price effect.", ["t4"], "price change reduced volume"),
        task("t10", "viz", "Line chart of monthly revenue showing the July 2025 break.", ["t1"]),
        task("t11", "viz", "Horizontal bar chart of H1->H2 revenue change by region x segment.", ["t3"]),
        task("t12", "viz", "Line chart of monthly partner marketing spend showing the cut.", ["t6"]),
    ],
}

synth_v1 = {
    "direct_answer": ("Revenue fell 1.85M (-5.7%) from H1 to H2 2025. The decline is concentrated in EMEA Enterprise, "
                      "Electronics volume after a price increase, and the Partner channel after a marketing cut."),
    "answer_value": -1851992.05, "answer_label": "EMEA Enterprise",
    "findings": [
        {"claim": "Revenue fell 1.85M (-5.7%) from 32.35M in H1 2025 to 30.50M in H2 2025; H2 2025 still grew 6.3% year over year versus 82.3% in H1, so growth stalled sharply.",
         "evidence": ["t2"], "confidence": "high"},
        {"claim": "EMEA Enterprise revenue dropped 3.59M (-44.0%), equal to 194% of the net decline, because these accounts churned.",
         "evidence": ["t3"], "confidence": "high"},
        {"claim": "Electronics revenue fell 3.15M: units -31.0% while average unit price rose 17.2%; the volume effect (-5.10M) outweighed the price effect (+1.95M).",
         "evidence": ["t4", "t9"], "confidence": "high"},
        {"claim": "Partner-channel revenue fell 4.58M with orders -28.0%, coinciding with a 59.9% cut in average monthly partner spend.",
         "evidence": ["t5", "t8"], "confidence": "medium"},
        {"claim": "Other segments grew: North America Enterprise +0.32M and APAC Enterprise +0.49M, so the decline is not broad-based.",
         "evidence": ["t3"], "confidence": "high"},
    ],
}

critique_v1 = {
    "approved": False,
    "issues": [
        {"severity": "major", "finding_index": 1,
         "problem": "'194% of the net decline' is not in any evidence (mental arithmetic), and 'because these accounts churned' is asserted without account-level evidence; t7 is a restricted contact list, not an analysis.",
         "suggested_fix": "Compare the EMEA Enterprise drop with the net decline without inventing a ratio, and quantify churned accounts and their H1 revenue."},
        {"severity": "minor", "finding_index": 3,
         "problem": "Partner spend and revenue both trend upward; level correlation is weak (r = 0.395). Cite the month-over-month correlation and keep causal language hedged.",
         "suggested_fix": "Use pearson_r_month_over_month from t8."},
        {"severity": "minor", "finding_index": None,
         "problem": "Drivers overlap (EMEA Enterprise buys largely through Partner; Electronics sells in every region), so their contributions must not be summed.",
         "suggested_fix": "State that the drivers are overlapping, not additive."},
    ],
    "follow_up_tasks": [
        task("t13", "sql", "For Enterprise accounts by region: accounts active in H1 2025, accounts with H1 revenue but zero H2 2025 revenue (churned), churn rate %, and H1 revenue of churned accounts.", hypothesis="region/segment concentration"),
    ],
}

synth_v2 = {
    "direct_answer": ("Revenue fell 1.85M (-5.7%) from H1 to H2 2025. Three overlapping drivers explain it: churn of EMEA "
                      "Enterprise accounts (45 of 101 stopped buying), a fall in Electronics volume after a 17.2% price increase, "
                      "and a weaker Partner channel after partner marketing spend was cut 59.9%."),
    "answer_value": -1851992.05, "answer_label": "EMEA Enterprise",
    "findings": [
        {"claim": "Revenue fell 1.85M (-5.7%) from 32.35M in H1 2025 to 30.50M in H2 2025; H2 2025 grew only 6.3% year over year versus 82.3% in H1, so the slowdown is not a seasonal artefact.",
         "evidence": ["t2"], "confidence": "high"},
        {"claim": "EMEA Enterprise revenue dropped 3.59M (-44.0%), the largest decline of any region-segment and larger on its own than the 1.85M net company decline.",
         "evidence": ["t3", "t2"], "confidence": "high"},
        {"claim": "45 of 101 EMEA Enterprise accounts active in H1 placed no orders in H2 (churn rate 44.6% vs 3.4% in LATAM and 1.7% in North America); those accounts generated 3.26M in H1.",
         "evidence": ["t13"], "confidence": "high"},
        {"claim": "Electronics revenue fell 3.15M: units -31.0% while average unit price rose 17.2%; the volume effect (-5.10M) outweighed the price effect (+1.95M).",
         "evidence": ["t4", "t9"], "confidence": "high"},
        {"claim": "Partner-channel revenue fell 4.58M with orders -28.0% after average monthly partner spend was cut 59.9%; month-over-month spend and partner revenue are strongly correlated (r = 0.763, p = 2.3e-05), though this is observational.",
         "evidence": ["t5", "t8"], "confidence": "medium"},
        {"claim": "The decline is not broad-based: North America Enterprise grew 0.32M and APAC Enterprise 0.49M, and Online revenue rose 2.17M. The three drivers overlap and must not be summed.",
         "evidence": ["t3", "t5"], "confidence": "high"},
    ],
}

critique_v2 = {
    "approved": True,
    "issues": [
        {"severity": "minor", "finding_index": 4,
         "problem": "The partner spend cut and EMEA Enterprise churn start in the same month; a holdout test is needed to establish the causal effect of spend.",
         "suggested_fix": "Mention in limitations and recommend a controlled budget test."},
    ],
    "follow_up_tasks": [],
}

report = {
    "title": "Why revenue fell in H2 2025: EMEA Enterprise churn, an Electronics price rise and a weaker Partner channel",
    "executive_summary": (
        "Revenue fell **1.85M (-5.7%)** from H1 to H2 2025 [t2], breaking a strong growth trend: year-over-year growth slowed "
        "from 82.3% in H1 to 6.3% in H2. The decline is concentrated, not broad-based. **45 of 101 EMEA Enterprise accounts "
        "stopped buying** [t13], Electronics **units fell 31.0%** after a 17.2% price increase [t4], and the **Partner channel "
        "lost 4.58M** after partner marketing spend was cut 59.9% [t5][t8]. Recovering churned EMEA accounts and revisiting "
        "Electronics pricing are the two highest-value actions."),
    "sections": [
        {"heading": "The decline started in July and is not seasonal",
         "body": "Revenue grew through H1 2025 and dropped from July onwards. H2 is normally the stronger half, yet H2 2025 came in at 30.50M against 32.35M in H1 [t2]. Year over year, H2 2025 was still up 6.3%, compared with 82.3% in H1 — the break is a genuine slowdown, not a calendar effect [t2].",
         "chart": "t10"},
        {"heading": "Driver 1 — EMEA Enterprise accounts churned",
         "body": "EMEA Enterprise revenue fell 3.59M (-44.0%), more than the entire 1.85M net decline [t3][t2]. The cause is lost accounts rather than smaller orders: 45 of 101 accounts active in H1 placed no orders in H2, a 44.6% churn rate versus 3.4% in LATAM and 1.7% in North America [t13]. Those accounts were worth 3.26M in H1 [t13]. An approved outreach list of the churned accounts with contacts is available to account managers [t7].",
         "chart": "t11"},
        {"heading": "Driver 2 — Electronics volume fell after a price increase",
         "body": "Average Electronics unit price rose 17.2% while units fell 31.0% [t4]. The price gain added 1.95M but the lost volume cost 5.10M, a net 3.15M decline [t9]. Every other category grew in both volume and revenue [t4][t9], which points to the Electronics price change rather than weaker overall demand.",
         "chart": None},
        {"heading": "Driver 3 — The Partner channel weakened after its marketing budget was cut",
         "body": "Partner orders fell 28.0% and Partner revenue fell 4.58M, while Online revenue grew 2.17M [t5]. Average monthly partner spend was cut 59.9%, and month-over-month changes in spend track partner revenue closely (r = 0.763) [t8]. This is correlational: the spend cut coincides with the EMEA churn, and Enterprise accounts buy heavily through partners.",
         "chart": "t12"},
        {"heading": "What did not cause the decline",
         "body": "- North America Enterprise (+0.32M) and APAC Enterprise (+0.49M) both grew [t3].\n- SMB and Consumer revenue grew in every region [t3].\n- The three drivers overlap (for example, churned EMEA Enterprise accounts bought Electronics through partners), so their effects must not be added together.",
         "chart": None},
    ],
    "recommendations": [
        {"action": "Run a win-back programme for the 45 churned EMEA Enterprise accounts, starting with the highest-value ones on the approved list.",
         "rationale": "Churned accounts were worth 3.26M in H1 and explain most of the EMEA Enterprise drop [t13].",
         "expected_impact": "Directly targets the 3.26M H1 run-rate that was lost.",
         "priority": "P1", "owner": "Sales EMEA"},
        {"action": "Re-test Electronics pricing: roll back part of the increase or offer volume tiers, and measure elasticity with a controlled test.",
         "rationale": "The volume loss (5.10M) was much larger than the price gain (1.95M) [t9].",
         "expected_impact": "Recovering lost Electronics volume is the largest single revenue lever by category.",
         "priority": "P1", "owner": "Pricing"},
        {"action": "Restore Partner marketing in a staged rollout with a holdout group of partners to measure the causal return on spend.",
         "rationale": "Partner revenue fell 4.58M after the spend cut, and spend and revenue move together month to month [t5][t8].",
         "expected_impact": "Establishes whether each spend dollar pays back before the full budget is reinstated.",
         "priority": "P2", "owner": "Marketing"},
        {"action": "Add account-level churn and price-elasticity alerts by region and segment to the revenue dashboard.",
         "rationale": "The EMEA churn and the Electronics volume drop were visible within a month but were not acted on [t1][t13].",
         "expected_impact": "Detects similar shocks within weeks rather than a full half-year.",
         "priority": "P3", "owner": "Revenue Operations"},
    ],
    "limitations": [
        "The three drivers overlap and their contributions are not additive.",
        "The Partner spend effect is correlational; the spend cut and the EMEA churn start in the same month, so a holdout test is needed.",
        "Reasons for churn (competitor, service issue, budget) are not in the warehouse and should be gathered by account managers.",
    ],
}

viz = [
    {"chart_type": "line", "source": "t1", "x": "month", "y": ["revenue"],
     "title": "Monthly revenue grew through June 2025, then dropped", "x_label": "", "y_label": "Revenue (USD)"},
    {"chart_type": "barh", "source": "t3", "x": "region_segment", "y": ["revenue_change"],
     "title": "EMEA Enterprise drove the H1→H2 2025 decline", "x_label": "Revenue change, H2 vs H1 2025 (USD)"},
    {"chart_type": "line", "source": "t6", "x": "month", "y": ["partner_spend"],
     "title": "Partner marketing spend was cut sharply from July 2025",
     "x_label": "", "y_label": "Monthly partner spend (USD)"},
]


def q(k, why):
    return {"sql": SQL[k], "rationale": why}


cassette = {
    "meta": {"model": "gpt-4.1-mini", "kind": "hand-authored demo fixture", "question": QUESTION},
    "calls": {
        "data_analyst": [explore, synth_v1, synth_v2],
        "planner": [plan],
        "sql_agent": [
            q("t1", "Monthly revenue to see the trend and seasonality."),
            q("t2", "Half-year totals with period-over-period and year-over-year changes."),
            q("t3", "Locate the decline by region and segment."),
            q("t4_bad", "Category units and prices."),
            q("t4", "Category revenue, units and average unit price; fixed column name from the error."),
            q("t5", "Channel orders and revenue; aggregate per order first to avoid fan-out."),
            q("t6", "Join monthly partner spend to monthly partner revenue."),
            q("t7", "Accounts with H1 revenue and no H2 orders, with contacts for outreach."),
            q("t13", "Account-level churn by region for Enterprise."),
        ],
        "python_agent": [
            {"code": PY["t8"], "rationale": "Level and differenced correlations separate a real relationship from a shared trend."},
            {"code": PY["t9"], "rationale": "Exact additive price/volume split of each category's revenue change."},
        ],
        "viz_agent": viz,
        "critic": [critique_v1, critique_v2],
        "report_agent": [report],
    },
}

if __name__ == "__main__":
    out = Path(__file__).resolve().parents[1] / "cassettes" / "sales_decline.json"
    out.write_text(json.dumps(cassette, indent=2))
    print(f"wrote {out}")
