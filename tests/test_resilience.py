"""Failure modes seen on small local models: over-long prompts, unparseable outputs late in the run."""

import copy
import json

from conftest import CASSETTE, QUESTION

from ads.agents.context import evidence_block
from ads.agents.planner import validate_plan
from ads.agents.schemas import TaskSpec
from ads.graph.engine import Engine


def _cassette(tmp_path, mutate):
    data = json.loads(open(CASSETTE).read())
    mutate(data["calls"])
    p = tmp_path / "broken.json"
    p.write_text(json.dumps(data))
    return str(p)


def test_failed_resynthesis_still_produces_report(settings, warehouse, tmp_path):
    # the 2nd synthesis is garbage (like a model replying in prose): keep v1 and report it, flagged
    cas = _cassette(tmp_path, lambda c: c["data_analyst"].__setitem__(2, {"oops": "plain text"}))
    r = Engine(settings.with_(auto_approve=True, cassette=cas), warehouse=warehouse).start(QUESTION)
    assert r.status == "completed_with_issues", r.error
    md = open(f"{r.run_dir}/report.md").read()
    assert "previous draft" in md and "Limitations" in md


def test_failed_report_agent_falls_back_to_assembled_report(settings, warehouse, tmp_path):
    cas = _cassette(tmp_path, lambda c: c["report_agent"].__setitem__(0, {"bad": 1}))
    r = Engine(settings.with_(auto_approve=True, cassette=cas), warehouse=warehouse).start(QUESTION)
    assert r.status == "completed_with_issues"
    md = open(f"{r.run_dir}/report.md").read()
    assert "assembled automatically" in md and "45 of 101" in md  # findings survive


def test_evidence_fits_budget():
    arts = {f"t{i}": {"task_id": f"t{i}", "agent": "sql", "objective": "x" * 80, "status": "ok",
                      "sql": "SELECT " + "a, " * 400 + "b FROM t",
                      "preview": "\n".join(["col1 col2"] + [f"{j} {j * 2}" for j in range(15)] + ["... (500 rows total)"])}
            for i in range(1, 14)}
    full = evidence_block(arts, full=True)
    small = evidence_block(arts, full=True, max_chars=6000)
    assert len(full) > 15000 and len(small) <= 6100
    assert "[t13]" in small or "truncated" in small


def test_plan_requires_a_chart():
    t = [TaskSpec(id="t1", agent="sql", objective="x")]
    assert validate_plan(t, require_viz=True) and not validate_plan(t)


def _lookup_cassette(tmp_path):
    sql = ("SELECT 100.0 * (SUM(CASE WHEN o.order_date >= DATE '2025-07-01' THEN i.quantity * i.unit_price END) / "
           "SUM(CASE WHEN o.order_date < DATE '2025-07-01' THEN i.quantity * i.unit_price END) - 1) AS hoh_change_pct "
           "FROM order_items i JOIN orders o ON o.order_id = i.order_id WHERE o.order_date >= DATE '2025-01-01'")
    calls = {
        "data_analyst": [
            {"complexity": "lookup", "observations": ["orders 2024-2025"], "metric_definition": "SUM(quantity*unit_price)",
             "hypotheses": [{"statement": "n/a", "how_to_test": "one query"}]},
            {"direct_answer": "Revenue changed by -5.72% from H1 to H2 2025.", "answer_value": -5.7249, "answer_label": None,
             "findings": [{"claim": "Revenue changed by -5.72% from H1 2025 to H2 2025.", "evidence": ["t1"], "confidence": "high"}]},
        ],
        "planner": [{"restated_question": "H1->H2 2025 % change", "tasks": [
            {"id": "t1", "agent": "sql", "objective": "H1->H2 2025 revenue % change", "inputs": []}]}],
        "sql_agent": [{"sql": sql, "rationale": "direct"}],
        "critic": [{"approved": True, "issues": [], "follow_up_tasks": []}],
        "report_agent": [{"title": "H2 vs H1", "executive_summary": "Revenue changed by -5.72% [t1].",
                          "sections": [{"heading": "Result", "body": "See [t1]."}],
                          "recommendations": [{"action": "-", "rationale": "-", "expected_impact": "-", "priority": "P3"}]}],
    }
    p = tmp_path / "lookup.json"
    p.write_text(json.dumps({"meta": {"model": "test"}, "calls": calls}))
    return str(p)


def test_lookup_takes_the_short_path_and_scores(settings, warehouse, tmp_path):
    from ads.benchmark import run_benchmark

    tasks = json.loads(open("benchmarks/tasks.json").read())
    tp = tmp_path / "tasks.json"
    tp.write_text(json.dumps({"tasks": [t for t in tasks["tasks"] if t["id"] == "q02_hoh_pct"]}))
    cas = _lookup_cassette(tmp_path)
    out = run_benchmark(settings, str(tp), ["multi_agent"], out_dir=str(tmp_path / "res"),
                        factories={"multi_agent": lambda: Engine(settings.with_(auto_approve=True, cassette=cas),
                                                                 warehouse=warehouse)})
    row = out["rows"][0]
    assert row["correct"] and row["complexity"] == "lookup" and row["llm_calls"] == 6
    assert row["format_failures"] == 0 and out["summary"]["multi_agent"]["sql_execution_success"] == 1.0
    assert "\\$" in open(tmp_path / "res" / "latest.md").read()  # costs escaped for Markdown/LaTeX renderers


def test_row_cap_is_never_silent(settings, warehouse, tmp_path):
    """Seen live: an unfiltered query was capped by the guard and the agent summed a partial table."""
    from ads.baseline.single_agent import run_single_agent
    from ads.llm.base import CostTracker
    from ads.llm.providers import ReplayLLM

    calls = [{"content": "", "tool_calls": [{"id": "c1", "name": "run_sql", "args": {"sql": "SELECT order_id FROM orders"}}]},
             {"content": "", "tool_calls": [{"id": "c2", "name": "final_answer",
                                              "args": {"answer": "x", "report_markdown": "x"}}]}]
    p = tmp_path / "cap.json"
    p.write_text(json.dumps({"meta": {"model": "t"}, "calls": {"single_agent": calls}}))
    r = run_single_agent("q", settings.with_(max_sql_rows=10), llm=ReplayLLM(str(p), CostTracker()), warehouse=warehouse)
    log = json.loads(open(f"{r.run_dir}/manifest.json").read())["tool_log"]
    assert "TRUNCATED" in log[0]["result"] or "row cap" in json.dumps(log)


def test_bad_chart_specs_become_repairable_errors(tmp_path):
    """Specs seen from small models: series == x, x inside y, a numeric column as x."""
    import pandas as pd
    import pytest

    from ads.tools.charts import ChartError, render_chart

    df = pd.DataFrame({"month": pd.date_range("2025-01-01", periods=4, freq="MS"), "qty": [1.0, 2, 3, 4]})
    render_chart({"chart_type": "bar", "x": "month", "y": ["qty"], "series": "month", "title": "t"}, df, tmp_path / "a.png")
    for spec in ({"chart_type": "bar", "x": "month", "y": ["month", "qty"]},
                 {"chart_type": "bar", "x": "qty", "y": ["qty"]}):
        with pytest.raises(ChartError):
            render_chart({**spec, "title": "t"}, df, tmp_path / "b.png")


def test_unexpected_tool_error_fails_one_task_not_the_run(settings, warehouse, monkeypatch):
    import ads.graph.build as build

    def boom(*a, **k):
        raise ValueError("cannot insert month, already exists")
    monkeypatch.setattr(build, "render_chart", boom)  # every chart crashes
    eng = Engine(settings.with_(auto_approve=True), warehouse=warehouse)
    r = eng.start(QUESTION)
    assert r.status in ("completed", "completed_with_issues"), r.error
    st = eng.state(r.run_id)
    assert st["artifacts"]["t10"]["status"] == "failed" and "internal error" in st["artifacts"]["t10"]["error"]
    assert st["artifacts"]["t13"]["status"] == "ok"  # later work still ran


def test_grading_survives_text_in_number_field():
    from ads.benchmark import grade

    assert grade({"kind": "number", "rel_tol": 0.005}, 13709979.49, {"value": "13.71M"})[0]
    assert grade({"kind": "number", "rel_tol": 0.005}, 13709979.49, {"value": "result"})[0] is False


def test_fenced_code_and_sql_are_accepted():
    import pandas as pd

    from ads.tools.sandbox import run_python
    from ads.tools.sql_guard import check_sql

    r = run_python("```python\nresult = int(dfs['t1'].v.sum())\n```", {"t1": pd.DataFrame({"v": [1, 2]})})
    assert r.ok and r.result == 3, r.error
    assert check_sql("```sql\nSELECT order_id FROM orders;\n```", {"orders": ["order_id"]}).verdict == "allow"


def test_empty_answers_are_rejected_by_schema():
    import pytest
    from pydantic import ValidationError

    from ads.agents.schemas import Synthesis

    with pytest.raises(ValidationError):
        Synthesis.model_validate({"direct_answer": "", "findings": [{"claim": "x" * 20, "evidence": ["t1"], "confidence": "high"}]})


def test_ollama_repeat_abort_counts_as_runaway():
    from ads.llm.providers import _is_length

    assert _is_length(RuntimeError("Error code: 500 - {'error': {'message': 'prediction aborted, token repeat limit reached'}}"))
