"""Planner agent — decomposes the question into a DAG of typed tasks."""

from __future__ import annotations

from ads.agents.schemas import Plan, TaskSpec
from ads.llm.base import LLMClient, LLMError

SYSTEM = """You are the Planner agent of an autonomous analytics team. Turn the business
question and the analyst's hypotheses into an executable plan: a list of tasks, each
assigned to exactly one specialist agent.

Agents:
- sql:    writes ONE read-only SELECT against the warehouse and returns a tidy table.
          Do aggregation, joins, period comparisons, deltas and % changes here.
- python: statistics on upstream tables (inputs = ids of earlier tasks): correlation,
          significance tests, price/volume decomposition, contribution analysis, elasticity.
          It cannot query the database itself.
- viz:    renders ONE chart from ONE upstream table (inputs = exactly one id).

Rules:
- ids are t1, t2, ... in execution order; `inputs` may only reference earlier ids.
- Start with the top-line trend of the key metric, then one task per hypothesis.
- Every number the final report will state must be produced by a task (no mental math),
  so ask for deltas and percentages explicitly.
- Compare like with like (e.g. watch seasonality — consider year-over-year as well as
  period-over-period).
- Include 2-4 viz tasks for the most decision-relevant results.
- Columns marked SENSITIVE need human approval; only request them if the question
  genuinely needs individual-level data (e.g. an outreach list).
- At most {max_tasks} tasks. Objectives must be self-contained and specific
  (name the metric, grouping, periods and output columns)."""


def validate_plan(tasks: list[TaskSpec], existing: set[str] | None = None, max_tasks: int = 12,
                  require_viz: bool = False) -> list[str]:
    errs, seen = [], set(existing or ())
    if require_viz and not any(t.agent == "viz" for t in tasks):
        errs.append("The plan has no viz task; add 2-4 charts of the most decision-relevant results.")
    if len(tasks) + len(existing or ()) > max_tasks + 6:
        errs.append(f"Too many tasks ({len(tasks)}); max is {max_tasks}.")
    for t in tasks:
        if t.id in seen:
            errs.append(f"Duplicate task id {t.id}.")
        for i in t.inputs:
            if i not in seen:
                errs.append(f"{t.id} depends on {i}, which is not an earlier task.")
        if t.agent == "viz" and len(t.inputs) != 1:
            errs.append(f"{t.id}: viz tasks need exactly one input.")
        if t.agent == "python" and not t.inputs:
            errs.append(f"{t.id}: python tasks need at least one input table.")
        seen.add(t.id)
    return errs


def plan(llm: LLMClient, question: str, profile: str, exploration: dict, max_tasks: int = 12) -> Plan:
    hyps = "\n".join(f"- {h['statement']} (test: {h['how_to_test']})" for h in exploration["hypotheses"])
    obs = "\n".join(f"- {o}" for o in exploration["observations"])
    user = (f"Business question:\n{question}\n\nMetric: {exploration['metric_definition']}\n"
            f"Analyst observations:\n{obs}\n\nHypotheses:\n{hyps}\n\nWarehouse profile:\n{profile}")
    lookup = exploration.get("complexity") == "lookup"
    system = SYSTEM.format(max_tasks=3 if lookup else max_tasks)
    if lookup:
        system += ("\n\nThis question is a direct LOOKUP: use 1-2 sql tasks (plus python only if a statistic is "
                   "required). No charts and no hypothesis branches are needed.")
    for _ in range(3):
        p = llm.structured("planner", system, user, Plan)
        errs = validate_plan(p.tasks, max_tasks=3 if lookup else max_tasks, require_viz=not lookup)
        if not errs:
            return p
        user += "\n\nYour previous plan was invalid:\n- " + "\n- ".join(errs) + "\nReturn a corrected plan."
    raise LLMError(f"Planner could not produce a valid plan: {errs}")
