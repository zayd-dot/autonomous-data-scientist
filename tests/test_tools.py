"""SQL guard, Python sandbox and chart renderer."""

import pandas as pd
import pytest

from ads.tools.charts import ChartError, render_chart
from ads.tools.sandbox import run_python, validate_code, PolicyViolation
from ads.tools.sql_guard import check_sql

K = {"customers": ["customer_id", "email", "contact_name", "segment"], "orders": ["order_id", "customer_id"]}
S = ("customers.email", "customers.contact_name")


@pytest.mark.parametrize("sql", [
    "DELETE FROM orders", "DROP TABLE orders", "INSERT INTO orders VALUES (1, 2)",
    "UPDATE orders SET customer_id = 1", "SELECT 1; DROP TABLE orders",
    "SELECT * FROM read_csv('/etc/passwd')", "SELECT getenv('HOME')", "ATTACH 'x.db'",
    "COPY orders TO 'out.csv'", "SELECT * FROM secrets", "CREATE TABLE t AS SELECT 1",
])
def test_guard_rejects_unsafe(sql):
    assert check_sql(sql, K, S).verdict == "reject"


@pytest.mark.parametrize("sql,expected", [
    ("SELECT segment, COUNT(*) FROM customers GROUP BY 1", "allow"),  # COUNT(*) is not SELECT *
    ("SELECT o.* FROM orders o JOIN customers c USING (customer_id)", "allow"),
    ("SELECT email FROM customers", "needs_approval"),
    ("SELECT * FROM customers", "needs_approval"),
    ("SELECT c.* FROM orders o JOIN customers c USING (customer_id)", "needs_approval"),
    ("WITH x AS (SELECT contact_name FROM customers) SELECT COUNT(*) FROM x", "needs_approval"),
])
def test_guard_pii_detection(sql, expected):
    assert check_sql(sql, K, S).verdict == expected


def test_guard_adds_row_cap():
    r = check_sql("SELECT order_id FROM orders", K, S, max_rows=50)
    assert r.verdict == "allow" and r.sql.endswith("LIMIT 50")


@pytest.mark.parametrize("code", [
    "import os\nresult = 1", "result = open('/etc/passwd').read()", "result = ().__class__",
    "result = pd.io.common.os.system('id')", "import subprocess\nresult = 1",
    "result = __import__('os')", "result = eval('1')", "dfs['a'].to_csv('x.csv')\nresult = 1", "x = 1",
])
def test_sandbox_policy(code):
    with pytest.raises(PolicyViolation):
        validate_code(code)


def test_sandbox_runs_statistics():
    df = pd.DataFrame({"x": range(10), "y": [2 * i + 1 for i in range(10)]})
    r = run_python("from scipy import stats\nr, p = stats.pearsonr(dfs['t1'].x, dfs['t1'].y)\n"
                   "result = {'r': r, 'table': dfs['t1'].describe()}", {"t1": df})
    assert r.ok, r.error
    assert r.result["r"] == pytest.approx(1.0)
    assert r.result["table"]["__table__"]


def test_sandbox_returns_dataframe_and_errors():
    df = pd.DataFrame({"g": ["a", "b", "a"], "v": [1, 2, 3]})
    r = run_python("result = dfs['t1'].groupby('g', as_index=False)['v'].sum()", {"t1": df})
    assert r.ok and r.table.shape == (2, 2)
    bad = run_python("result = 1 / 0", {"t1": df})
    assert not bad.ok and "ZeroDivisionError" in bad.error


def test_sandbox_timeout():
    r = run_python("while True:\n    pass\nresult = 1", {}, timeout_s=2)
    assert not r.ok and "Timeout" in r.error


def test_chart_renderer(tmp_path):
    df = pd.DataFrame({"m": pd.date_range("2025-01-01", periods=6, freq="MS"), "rev": [1, 2, 3, 2, 1, 4]})
    p = render_chart({"chart_type": "line", "x": "m", "y": ["rev"], "title": "t"}, df, tmp_path / "c.png")
    assert p.exists() and p.stat().st_size > 1000
    with pytest.raises(ChartError):
        render_chart({"chart_type": "line", "x": "m", "y": ["nope"], "title": "t"}, df, tmp_path / "d.png")


@pytest.mark.parametrize("tail", ['"""', '"""; "result_format": "object"', "'"])
def test_guard_rejects_untokenizable_sql(tail):
    """A local model left stray quotes after the query; this must be a repairable rejection, not a crash."""
    r = check_sql("SELECT order_id FROM orders ORDER BY order_id;" + tail, K, S)
    assert r.verdict == "reject" and "does not parse" in r.reasons[0]
