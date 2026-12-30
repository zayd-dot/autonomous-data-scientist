"""Single-agent baseline: one tool-calling LLM loop (ReAct style) with the SAME tools
and SAME safety layer (SQL guard, sandbox) as the multi-agent system — but no
planner, no specialist prompts, no critic. This isolates the value of the
engineered workflow in the benchmark."""

from __future__ import annotations

import json
import time
import uuid

import pandas as pd

from ads.agents.context import df_preview
from ads.config import Settings
from ads.data.warehouse import QueryError, Warehouse, get_warehouse
from ads.graph.engine import RunResult
from ads.llm.base import CostTracker, LLMClient, LLMError
from ads.llm.providers import build_llm
from ads.tools.sandbox import run_python
from ads.tools.sql_guard import check_sql

SYSTEM = """You are a data scientist with access to a SQL warehouse ({dialect} dialect) and a
Python sandbox. Answer the user's question by querying the data. Use tools step by step:
- run_sql: one read-only SELECT. Results are stored under an id (q1, q2, ...).
- run_python: pandas/numpy/scipy code over stored results (`dfs['q1']`); assign `result`.
- final_answer: call once with your answer, a headline value/label, and a short markdown report.
Every number in your answer must come from a tool result.

Warehouse profile:
{profile}"""

TOOLS = [
    {"type": "function", "function": {
        "name": "run_sql", "description": "Execute one read-only SQL SELECT and get a preview of the result.",
        "parameters": {"type": "object", "properties": {"sql": {"type": "string"}}, "required": ["sql"]}}},
    {"type": "function", "function": {
        "name": "run_python", "description": "Run Python over stored query results. dfs['q1'] etc. Assign `result`.",
        "parameters": {"type": "object", "properties": {
            "code": {"type": "string"},
            "inputs": {"type": "array", "items": {"type": "string"}, "description": "ids like q1"}},
            "required": ["code", "inputs"]}}},
    {"type": "function", "function": {
        "name": "final_answer", "description": "Submit the final answer.",
        "parameters": {"type": "object", "properties": {
            "answer": {"type": "string"},
            "answer_value": {"type": ["number", "null"]},
            "answer_label": {"type": ["string", "null"]},
            "report_markdown": {"type": "string"}},
            "required": ["answer", "report_markdown"]}}},
]


def run_single_agent(question: str, settings: Settings, llm: LLMClient | None = None,
                     warehouse: Warehouse | None = None, max_steps: int = 16) -> RunResult:
    t0 = time.perf_counter()
    tracker = llm.tracker if llm else CostTracker()
    llm = llm or build_llm(settings, tracker)
    wh = warehouse or get_warehouse(settings)
    run_id = "single-" + time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    run_dir = settings.runs_path / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    known = {t: [c for c, _ in cols] for t, cols in wh.schema().items()}
    msgs = [{"role": "system", "content": SYSTEM.format(dialect=wh.dialect, profile=wh.profile(settings.sensitive_columns))},
            {"role": "user", "content": question}]
    tables: dict[str, pd.DataFrame] = {}
    stats = {"sql_queries": 0, "sql_errors": 0, "python_runs": 0, "python_errors": 0, "steps": 0, "no_tool_turns": 0}
    log, final = [], None

    for step in range(max_steps):
        stats["steps"] = step + 1
        try:
            turn = llm.tool_step("single_agent", msgs, TOOLS)
        except LLMError as e:
            return _done(run_id, run_dir, "failed", tracker, t0, stats, log, error=str(e))
        msgs.append({"role": "assistant", "content": turn.content,
                     "tool_calls": [{"id": c.id, "name": c.name, "args": c.args} for c in turn.tool_calls]})
        if not turn.tool_calls:
            stats["no_tool_turns"] += 1
            msgs.append({"role": "user", "content": "Use the tools; finish by calling final_answer."})
            continue
        for call in turn.tool_calls:
            if call.name == "final_answer":
                final = call.args
                out = "submitted"
            elif call.name == "run_sql":
                stats["sql_queries"] += 1
                g = check_sql(call.args.get("sql", ""), known, settings.sensitive_columns, wh.dialect,
                              settings.max_sql_rows)
                if g.verdict == "reject" or (g.verdict == "needs_approval" and not settings.auto_approve):
                    stats["sql_errors"] += 1
                    out = "Rejected: " + "; ".join(g.reasons or ["needs human approval"])
                else:
                    try:
                        df = wh.query(g.sql, settings.sql_timeout_s)
                        qid = f"q{len(tables) + 1}"
                        tables[qid] = df
                        out = f"Stored as {qid}.\n{df_preview(df, 25)}"
                        if len(df) >= settings.max_sql_rows:
                            out += (f"\nWARNING: the result hit the {settings.max_sql_rows}-row cap and is TRUNCATED. "
                                    "Totals computed from it are wrong; aggregate in SQL instead.")
                    except QueryError as e:
                        stats["sql_errors"] += 1
                        out = f"SQL error: {str(e)[:600]}"
                log.append({"tool": "run_sql", "sql": call.args.get("sql"), "result": out[:300]})
            elif call.name == "run_python":
                stats["python_runs"] += 1
                ins = {i: tables[i] for i in call.args.get("inputs", []) if i in tables}
                r = run_python(call.args.get("code", ""), ins, settings.python_timeout_s, settings.python_memory_mb)
                if r.ok:
                    out = json.dumps(r.result, default=str)[:3000]
                else:
                    stats["python_errors"] += 1
                    out = f"Error: {r.error}"
                log.append({"tool": "run_python", "code": call.args.get("code"), "result": out[:300]})
            else:
                out = f"Unknown tool {call.name}"
            msgs.append({"role": "tool", "tool_call_id": call.id, "content": out})
        if final:
            break

    if not final:
        return _done(run_id, run_dir, "failed", tracker, t0, stats, log, error=f"no final_answer within {max_steps} steps")
    (run_dir / "report.md").write_text(f"# Single-agent report\n\n> {question}\n\n{final.get('report_markdown', '')}\n")
    return _done(run_id, run_dir, "completed", tracker, t0, stats, log, final=final)


def _done(run_id, run_dir, status, tracker, t0, stats, log, final=None, error=None) -> RunResult:
    (run_dir / "manifest.json").write_text(json.dumps({
        "run_id": run_id, "system": "single_agent", "status": status, "stats": stats, "tool_log": log,
        "answer": final, "usage": tracker.totals(), "error": error}, indent=2, default=str))
    ans = {"text": final.get("answer"), "value": final.get("answer_value"), "label": final.get("answer_label")} if final else None
    r = RunResult(run_id, status, str(run_dir), report_path=str(run_dir / "report.md") if final else None,
                  answer=ans, usage=tracker.totals(), error=error, duration_s=round(time.perf_counter() - t0, 2))
    r.stats = stats  # type: ignore[attr-defined]
    return r
