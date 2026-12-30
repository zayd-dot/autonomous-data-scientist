"""Synthetic data carries the planted causes; the critic catches untraceable numbers."""

import pytest

from ads.agents.critic import deterministic_checks, extract_numbers, number_supported

H = """WITH r AS (SELECT {dim} AS k, o.order_date, i.quantity * i.unit_price AS rev
  FROM order_items i JOIN orders o USING (order_id) JOIN customers c USING (customer_id)
  JOIN regions rg USING (region_id) JOIN products p USING (product_id) WHERE o.order_date >= DATE '2025-01-01')
SELECT k, SUM(CASE WHEN order_date >= DATE '2025-07-01' THEN rev ELSE 0 END)
        - SUM(CASE WHEN order_date < DATE '2025-07-01' THEN rev ELSE 0 END) AS delta
FROM r GROUP BY 1 ORDER BY delta LIMIT 1"""


@pytest.mark.parametrize("dim,expected", [
    ("rg.region_name", "EMEA"), ("p.category", "Electronics"), ("o.channel", "Partner"), ("c.segment", "Enterprise"),
])
def test_planted_causes_are_recoverable(warehouse, dim, expected):
    assert warehouse.query(H.format(dim=dim)).iloc[0, 0] == expected


def test_profile_hides_pii(warehouse):
    prof = warehouse.profile(("customers.email", "customers.contact_name"))
    assert "SENSITIVE" in prof and "@example.com" not in prof
    assert "order_items" in prof and "range=[2024-01-01" in prof


def test_number_extraction_and_matching():
    nums = {n.text: n for n in extract_numbers("fell 1.85M (-5.7%) in Q3 2025, r = 0.763, p = 2.3e-05, 45 accounts, 194%")}
    assert set(nums) == {"1.85M", "-5.7%", "0.763", "2.3e-05", "45", "194%"}  # Q3 / 2025 ignored
    ev = [-1851992.05, -5.72, 0.763, 2.31e-05, 45]
    assert number_supported(nums["1.85M"], ev)
    assert number_supported(nums["-5.7%"], ev)
    assert number_supported(nums["2.3e-05"], ev)
    assert not number_supported(nums["194%"], ev)


def test_deterministic_checks(tmp_path):
    import pandas as pd

    p = tmp_path / "t1.parquet"
    pd.DataFrame({"region": ["EMEA"], "delta": [-3585606.46]}).to_parquet(p)
    arts = {"t1": {"status": "ok", "data_path": str(p), "result": None},
            "t2": {"status": "failed", "data_path": None, "result": None}}
    syn = {"findings": [
        {"claim": "EMEA fell 3.59M.", "evidence": ["t1"]},
        {"claim": "EMEA fell 3.59M, 194% of the decline.", "evidence": ["t1"]},
        {"claim": "Something.", "evidence": ["t2", "t9"]},
    ]}
    issues = deterministic_checks(syn, arts, "why did revenue fall?")
    checks = {(i["finding_index"], i["check"]) for i in issues}
    assert (0, "numbers_traceable") not in checks
    assert (1, "numbers_traceable") in checks
    assert {(2, "evidence_ok"), (2, "evidence_exists")} <= checks
