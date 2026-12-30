"""Specialist agents: SQL, Python (statistics) and Visualization.

Each produces a structured artifact (query / code / chart spec). Execution and the
self-correction loop live in the graph nodes so retries are visible in the trace.
"""

from __future__ import annotations

from ads.agents.schemas import ChartSpec, PythonCode, SQLQuery
from ads.llm.base import LLMClient

SQL_SYSTEM = """You are the SQL agent. Write exactly ONE read-only SELECT statement in the
{dialect} dialect that fulfils the task.
- Use only tables/columns that exist in the profile; qualify columns when joining.
- Beware join fan-out: aggregate line items before joining to coarser tables if needed.
- Aggregate in SQL; return a tidy, small result with clear snake_case aliases.
- Compute requested deltas / % changes in SQL (pct as a percentage, e.g. -12.3).
- Dates: use date_trunc('month', col) / date_trunc('quarter', col); literal dates as DATE '2025-07-01'.
- Do not SELECT * and do not read SENSITIVE columns unless the task explicitly requires them.
- ORDER BY something meaningful.
If a previous attempt failed, read the error and fix the cause."""

PY_SYSTEM = """You are the Python agent (statistics). Write Python that runs in a sandbox.
- Inputs: `dfs` is a dict of pandas DataFrames keyed by upstream task id. `pd`, `np` are
  pre-imported; you may import scipy, math, statistics.
- No file, network or OS access; no plotting; no printing large data.
- Assign the output to `result`: either a DataFrame, or a dict of clearly named scalars
  (and optionally DataFrames). Round floats to sensible precision.
- Report the statistic AND its uncertainty where meaningful (p-value, CI, n).
If a previous attempt failed, read the error and fix the cause."""

VIZ_SYSTEM = """You are the Visualization agent. Choose a chart that makes ONE point clearly
and return a ChartSpec (rendering is done for you).
- change over time -> line; ranking/comparison of categories -> barh; composition over
  time -> stacked_bar; relationship of two measures -> scatter; few categories x 2 periods -> bar.
- One y-axis only: all `y` columns must share a unit. Use `series` for long-format data.
- Column names must match the source table exactly.
- Title states the takeaway (e.g. "EMEA drove most of the H2 decline"), not just the variables."""


def write_sql(llm: LLMClient, task: dict, profile: str, dialect: str, history: list[dict], bus: str) -> SQLQuery:
    user = f"Task {task['id']}: {task['objective']}\n\nWarehouse profile:\n{profile}"
    for h in history:
        user += f"\n\nPrevious attempt:\n{h['sql']}\nFailed with: {h['error']}"
    if bus:
        user += f"\n\n{bus}"
    return llm.structured("sql_agent", SQL_SYSTEM.format(dialect=dialect), user, SQLQuery)


def write_python(llm: LLMClient, task: dict, inputs_desc: str, history: list[dict], bus: str) -> PythonCode:
    user = f"Task {task['id']}: {task['objective']}\n\nAvailable inputs:\n{inputs_desc}"
    for h in history:
        user += f"\n\nPrevious attempt:\n```python\n{h['code']}\n```\nFailed with: {h['error']}"
    if bus:
        user += f"\n\n{bus}"
    return llm.structured("python_agent", PY_SYSTEM, user, PythonCode)


def write_chart(llm: LLMClient, task: dict, inputs_desc: str, history: list[dict]) -> ChartSpec:
    user = f"Task {task['id']}: {task['objective']}\n\nSource table(s):\n{inputs_desc}"
    for h in history:
        user += f"\n\nPrevious spec {h['spec']} failed: {h['error']}"
    return llm.structured("viz_agent", VIZ_SYSTEM, user, ChartSpec)
