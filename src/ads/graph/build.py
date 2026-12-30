"""The LangGraph workflow.

    profile ─► explore ─► plan ─► dispatch ──┬─► sql_generate ─┬─► approval (HITL) ─┐
                                    ▲         │        ▲        └──────────────┐     │
                                    │         │        └──── sql_execute ◄─────┴─────┘
                                    │         ├─► python_agent ──┐
                                    │         ├─► viz_agent ─────┤
                                    ├─────────┴──────────────────┘ (back to dispatch)
                                    │         └─► synthesize ─► critic ─┬─► report ─► END
                                    └───────── follow-up tasks ◄────────┤
                                               rewrite only  ─► synthesize

Routing uses ``Command(goto=...)`` so every decision is explicit, typed and traced.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd
from langgraph.graph import END, START, StateGraph
from langgraph.errors import GraphBubbleUp
from langgraph.types import Command, RetryPolicy, interrupt

from ads.agents import analyst, critic, planner, reporter
from ads.agents.context import columns_desc, df_preview, evidence_block, messages_for
from ads.agents.planner import validate_plan
from ads.agents.schemas import TaskSpec
from ads.agents.specialists import write_chart, write_python, write_sql
from ads.config import Settings
from ads.data.warehouse import QueryError, Warehouse
from ads.graph.state import AnalysisState
from ads.llm.base import CostTracker, LLMClient, LLMError
from ads.tools.charts import ChartError, render_chart
from ads.tools.sandbox import run_python
from ads.tools.sql_guard import check_sql
from ads.tracing import Tracer

AGENT_NODE = {"sql": "sql_generate", "python": "python_agent", "viz": "viz_agent"}


@dataclass
class RunContext:
    run_id: str
    run_dir: Path
    settings: Settings
    llm: LLMClient
    tracker: CostTracker
    tracer: Tracer
    warehouse: Warehouse
    known_tables: dict[str, list[str]] = field(default_factory=dict)


def _task(spec: TaskSpec | dict, origin: str) -> dict:
    d = spec.model_dump() if isinstance(spec, TaskSpec) else dict(spec)
    return {**d, "status": "pending", "attempts": 0, "history": [], "origin": origin}


def _artifact(task: dict, status: str, **kw) -> dict:
    base = {"task_id": task["id"], "agent": task["agent"], "objective": task["objective"],
            "inputs": task.get("inputs", []), "status": status, "origin": task.get("origin", "planner"),
            "sql": None, "code": None, "result": None, "preview": "", "data_path": None,
            "chart_path": None, "chart_spec": None, "error": None, "rationale": "", "contains_pii": False}
    base.update(kw)
    return base


def fallback_report(question: str, syn: dict, charts: dict[str, str], limitations: list[str]) -> dict:
    """Deterministic report from the synthesis, used when the report agent fails."""
    sections = [{"heading": "Findings", "chart": None, "body": "\n".join(
        f"- {f['claim']} " + " ".join(f"[{e}]" for e in f["evidence"]) for f in syn["findings"])}]
    sections += [{"heading": title, "body": "", "chart": cid} for cid, title in charts.items()]
    return {"title": f"Analysis: {question[:90]}", "executive_summary": syn["direct_answer"], "sections": sections,
            "recommendations": [{"action": "Review these findings with the business owners and agree next steps.",
                                 "rationale": "Recommendations were not generated automatically.",
                                 "expected_impact": "—", "priority": "P3", "owner": ""}],
            "limitations": limitations}


def build_graph(ctx: RunContext, checkpointer=None):
    S = ctx.settings
    llm = ctx.llm
    art_dir = ctx.run_dir / "artifacts"
    chart_dir = ctx.run_dir / "charts"
    art_dir.mkdir(parents=True, exist_ok=True)
    chart_dir.mkdir(parents=True, exist_ok=True)

    # characters of evidence per prompt (~4 chars/token, ~60 % of the prompt budget)
    ev_budget = int(S.max_prompt_tokens * 4 * 0.6) if S.max_prompt_tokens else 0

    def traced(name, fn, task_node: bool = False):
        def node(state: AnalysisState):
            with ctx.tracer.span(name, task=state.get("current_task")):
                if not task_node:
                    return fn(state)
                try:
                    return fn(state)
                except GraphBubbleUp:  # interrupts / control flow must pass through
                    raise
                except Exception as e:  # noqa: BLE001 - an unexpected tool error costs one task, never the run
                    tid = state.get("current_task") or (state.get("pending_sql") or {}).get("task_id")
                    if not tid:
                        raise
                    t = state["tasks"][tid]
                    return finish(state, tid, _artifact(t, "failed", attempts=t.get("attempts", 0),
                                                        error=f"internal error: {type(e).__name__}: {e}"[:400]),
                                  {"tasks": {tid: {"status": "failed"}}})
        node.__name__ = name
        return node

    # ------------------------------------------------------------------ helpers
    def finish(state, tid: str, art: dict, extra: dict | None = None) -> Command:
        """Mark a task done/failed, notify downstream agents, return to dispatcher."""
        tasks = state["tasks"]
        status = "done" if art["status"] == "ok" else "failed"
        msgs = []
        for other in state["task_order"]:
            o = tasks[other]
            if tid in o.get("inputs", []) and o["status"] == "pending":
                if status == "done":
                    cols = f", columns {art['columns']}" if art.get("columns") else ""
                    msgs.append({"sender": f"{art['agent']}_agent", "recipient": f"{o['agent']}_agent",
                                 "kind": "handoff",
                                 "content": f"{tid} is ready for {other}: {art.get('summary', '')}{cols}"})
                else:
                    msgs.append({"sender": f"{art['agent']}_agent", "recipient": "all", "kind": "failure",
                                 "content": f"{tid} failed: {(art.get('error') or '')[:200]}"})
        upd = {"tasks": {tid: {"status": status}}, "artifacts": {tid: art}, "bus": msgs,
               "current_task": None, "pending_sql": None, **(extra or {})}
        return Command(goto="dispatch", update=upd)

    def save_table(tid: str, df: pd.DataFrame) -> str:
        p = art_dir / f"{tid}.parquet"
        df.to_parquet(p, index=False)
        return str(p)

    # ------------------------------------------------------------------ nodes
    def profile(state):
        ctx.known_tables = {t: [c for c, _ in cols] for t, cols in ctx.warehouse.schema().items()}
        return {"profile": ctx.warehouse.profile(S.sensitive_columns), "status": "running",
                "revision": 0, "tasks": {}, "artifacts": {}}

    def explore(state):
        try:
            e = analyst.explore(llm, state["question"], state["profile"])
        except LLMError as ex:
            return Command(goto=END, update={"status": "failed", "error": str(ex)})
        return Command(goto="plan", update={"exploration": e.model_dump()})

    def plan(state):
        try:
            p = planner.plan(llm, state["question"], state["profile"], state["exploration"], S.max_tasks)
        except LLMError as ex:
            return Command(goto=END, update={"status": "failed", "error": str(ex)})
        tasks = {t.id: _task(t, "planner") for t in p.tasks}
        summary = "; ".join(f"{t.id}->{t.agent}" for t in p.tasks)
        return Command(goto="dispatch", update={
            "restated_question": p.restated_question, "tasks": tasks, "task_order": [t.id for t in p.tasks],
            "bus": [{"sender": "planner", "recipient": "all", "kind": "plan", "content": f"Plan: {summary}"}]})

    def dispatch(state):
        tasks = {k: dict(v) for k, v in state["tasks"].items()}
        upd_tasks, upd_arts = {}, {}
        changed = True
        while changed:  # cascade upstream failures
            changed = False
            for tid in state["task_order"]:
                t = tasks[tid]
                if t["status"] == "pending" and any(tasks.get(i, {}).get("status") == "failed" for i in t["inputs"]):
                    t["status"] = "failed"
                    upd_tasks[tid] = {"status": "failed"}
                    upd_arts[tid] = _artifact(t, "failed", error="skipped: an upstream task failed")
                    changed = True
        for tid in state["task_order"]:
            t = tasks[tid]
            if t["status"] == "pending" and all(tasks.get(i, {}).get("status") == "done" for i in t["inputs"]):
                upd_tasks[tid] = {"status": "running"}
                return Command(goto=AGENT_NODE[t["agent"]],
                               update={"current_task": tid, "tasks": upd_tasks, "artifacts": upd_arts})
        return Command(goto="synthesize", update={"current_task": None, "tasks": upd_tasks, "artifacts": upd_arts})

    # --- SQL agent: generate -> guard -> (approve) -> execute -> repair loop --------------
    def sql_generate(state):
        tid = state["current_task"]
        t = state["tasks"][tid]
        attempt = t["attempts"] + 1
        try:
            q = write_sql(llm, t, state["profile"], ctx.warehouse.dialect, t["history"],
                          messages_for(state.get("bus", []), "sql_agent"))
        except LLMError as ex:
            return finish(state, tid, _artifact(t, "failed", error=str(ex), attempts=attempt))
        g = check_sql(q.sql, ctx.known_tables, S.sensitive_columns, ctx.warehouse.dialect, S.max_sql_rows)
        if g.verdict == "reject":
            hist = t["history"] + [{"sql": q.sql, "error": "Rejected by SQL guard: " + "; ".join(g.reasons)}]
            if attempt >= S.max_repairs:
                return finish(state, tid, _artifact(t, "failed", sql=q.sql, attempts=attempt,
                                                    error=hist[-1]["error"]),
                              {"tasks": {tid: {"status": "failed", "history": hist, "attempts": attempt}}})
            return Command(goto="sql_generate", update={"tasks": {tid: {"attempts": attempt, "history": hist}}})
        pending = {"task_id": tid, "sql": g.sql, "rationale": q.rationale, "verdict": g.verdict,
                   "reasons": g.reasons, "sensitive_columns": g.sensitive_columns}
        return Command(goto="approval" if g.verdict == "needs_approval" else "sql_execute",
                       update={"pending_sql": pending, "tasks": {tid: {"attempts": attempt}}})

    def approval(state):
        p = state["pending_sql"]
        t = state["tasks"][p["task_id"]]
        if S.auto_approve:
            decision = {"approved": True, "by": "auto-approve policy", "comment": ""}
        else:
            # Pauses the graph; state is checkpointed until a human resumes it.
            decision = interrupt({"type": "sql_approval", "task_id": p["task_id"], "objective": t["objective"],
                                  "sql": p["sql"], "reasons": p["reasons"],
                                  "sensitive_columns": p["sensitive_columns"]})
        approved = bool(decision.get("approved"))
        rec = {"task_id": p["task_id"], "sql": p["sql"], "reasons": p["reasons"], "approved": approved,
               "by": decision.get("by", "human"), "comment": decision.get("comment", "")}
        msg = {"sender": "human", "recipient": "sql_agent", "kind": "approval",
               "content": f"{'APPROVED' if approved else 'DENIED'} {p['task_id']}: {rec['comment']}".strip()}
        if approved:
            return Command(goto="sql_execute", update={"approvals": [rec], "bus": [msg]})
        return finish(state, p["task_id"],
                      _artifact(t, "failed", sql=p["sql"], error=f"Denied by human reviewer. {rec['comment']}".strip(),
                                attempts=t["attempts"]),
                      {"approvals": [rec], "bus": [msg]})

    def sql_execute(state):
        p = state["pending_sql"]
        tid = p["task_id"]
        t = state["tasks"][tid]
        try:
            df = ctx.warehouse.query(p["sql"], S.sql_timeout_s)
        except QueryError as ex:
            hist = t["history"] + [{"sql": p["sql"], "error": str(ex)[:800]}]
            if t["attempts"] >= S.max_repairs:
                return finish(state, tid, _artifact(t, "failed", sql=p["sql"], error=str(ex)[:800],
                                                    attempts=t["attempts"]),
                              {"tasks": {tid: {"status": "failed", "history": hist}}})
            return Command(goto="sql_generate", update={"tasks": {tid: {"history": hist}}, "pending_sql": None})
        pii = bool(p["sensitive_columns"])
        capped = len(df) >= S.max_sql_rows
        preview = ("(restricted: contains approved sensitive columns — see artifact file)" if pii else df_preview(df))
        if capped:
            preview += (f"\nWARNING: the result hit the {S.max_sql_rows}-row cap and is TRUNCATED. "
                        "Totals or statistics computed from it are wrong; aggregate in SQL instead.")
        art = _artifact(t, "ok", sql=p["sql"], rationale=p["rationale"], data_path=save_table(tid, df),
                        preview=preview, truncated=capped,
                        columns=list(df.columns), n_rows=len(df), attempts=t["attempts"], contains_pii=pii,
                        summary=f"{len(df)} rows", repairs=len(t["history"]))
        return finish(state, tid, art)

    # --- Python agent (sandboxed statistics) ---------------------------------------------
    def python_agent(state):
        tid = state["current_task"]
        t = state["tasks"][tid]
        arts = state["artifacts"]
        inputs, desc = {}, []
        for i in t["inputs"]:
            a = arts.get(i, {})
            if a.get("data_path"):
                df = pd.read_parquet(a["data_path"])
                inputs[i] = df
                warn = "\n  WARNING: this table was truncated at the row cap; do not compute totals from it." if a.get("truncated") else ""
                desc.append(f"dfs['{i}'] — {a['objective']}{warn}\n  columns: {columns_desc(df)}\n"
                            + "\n".join("  " + ln for ln in df_preview(df, 8).splitlines()))
            elif a.get("result") is not None:
                desc.append(f"(task {i} produced scalars, not a table: {str(a['result'])[:300]})")
        if not inputs:
            return finish(state, tid, _artifact(t, "failed", error="no tabular inputs available"))
        hist = list(t["history"])
        bus = messages_for(state.get("bus", []), "python_agent")
        for attempt in range(1, S.max_repairs + 1):
            try:
                pc = write_python(llm, t, "\n\n".join(desc), hist, bus)
            except LLMError as ex:
                return finish(state, tid, _artifact(t, "failed", error=str(ex), attempts=attempt))
            r = run_python(pc.code, inputs, S.python_timeout_s, S.python_memory_mb)
            if r.ok:
                kw = {}
                if r.table is not None:
                    kw = {"data_path": save_table(tid, r.table), "preview": df_preview(r.table),
                          "columns": list(r.table.columns), "n_rows": len(r.table)}
                art = _artifact(t, "ok", code=pc.code, rationale=pc.rationale, result=r.result,
                                attempts=attempt, summary="statistics computed", repairs=len(hist), **kw)
                return finish(state, tid, art, {"tasks": {tid: {"status": "done", "history": hist}}})
            hist.append({"code": pc.code, "error": r.error})
        return finish(state, tid, _artifact(t, "failed", code=hist[-1]["code"], error=hist[-1]["error"],
                                            attempts=S.max_repairs),
                      {"tasks": {tid: {"status": "failed", "history": hist}}})

    # --- Visualization agent (declarative spec -> deterministic renderer) ----------------
    def viz_agent(state):
        tid = state["current_task"]
        t = state["tasks"][tid]
        arts = state["artifacts"]
        tables = {i: pd.read_parquet(arts[i]["data_path"]) for i in t["inputs"]
                  if arts.get(i, {}).get("data_path")}
        if not tables:
            return finish(state, tid, _artifact(t, "failed", error="source task produced no table"))
        desc = "\n\n".join(f"source '{i}' — {arts[i]['objective']}\n  columns: {columns_desc(df)}\n"
                           + "\n".join("  " + ln for ln in df_preview(df, 10).splitlines())
                           for i, df in tables.items())
        hist = []
        for attempt in range(1, S.max_repairs + 1):
            try:
                spec = write_chart(llm, t, desc, hist).model_dump()
            except LLMError as ex:
                return finish(state, tid, _artifact(t, "failed", error=str(ex), attempts=attempt))
            if spec["source"] not in tables:
                spec["source"] = next(iter(tables))
            try:
                path = render_chart(spec, tables[spec["source"]], chart_dir / f"{tid}.png")
            except ChartError as ex:
                hist.append({"spec": spec, "error": str(ex)})
                continue
            return finish(state, tid, _artifact(t, "ok", chart_spec=spec, chart_path=str(path),
                                                attempts=attempt, summary=spec["title"], repairs=len(hist)))
        return finish(state, tid, _artifact(t, "failed", error=hist[-1]["error"], attempts=S.max_repairs,
                                            chart_spec=hist[-1]["spec"]))

    # --- synthesis & validation ----------------------------------------------------------
    def synthesize(state):
        arts = state["artifacts"]
        ids = [i for i in state["task_order"] if i in arts and arts[i]["agent"] != "viz" and arts[i]["status"] == "ok"]
        failed = [i for i in state["task_order"] if i in arts and arts[i]["status"] != "ok"]
        evidence = evidence_block(arts, ids, max_chars=ev_budget)
        if failed:
            evidence += (f"\n\nTasks that FAILED (no output; never cite them): {', '.join(failed)}. "
                         "If a hypothesis depended on them, say it could not be tested.")
        try:
            syn = analyst.synthesize(llm, state["question"], state["exploration"], evidence,
                                     state.get("critic_feedback", "")[:3000],
                                     messages_for(state.get("bus", []), "data_analyst"))
        except LLMError as ex:
            if state.get("synthesis"):  # keep the work: report the last draft, flagged as unapproved
                note = f"Revising the findings failed ({str(ex)[:160]}); the report uses the previous draft, which the critic had not approved."
                return Command(goto="report", update={"unresolved": [note] + [
                    i["problem"] for i in (state.get("auto_issues") or []) + (state.get("critique") or {}).get("issues", [])
                    if i.get("severity") in ("blocker", "major")]})
            return Command(goto=END, update={"status": "failed", "error": str(ex)})
        s = syn.model_dump()
        return Command(goto="critic", update={"synthesis": s, "synthesis_history": [s]})

    def critic_node(state):
        arts, syn = state["artifacts"], state["synthesis"]
        auto = critic.deterministic_checks(syn, arts, state["question"])
        ids = [i for i in state["task_order"] if i in arts and arts[i]["agent"] != "viz"]
        try:
            c = critic.review(llm, state["question"], syn, evidence_block(arts, ids, full=True, max_chars=ev_budget),
                              auto, list(state["task_order"])).model_dump()
        except LLMError as ex:
            c = {"approved": False, "issues": [{"severity": "major", "finding_index": None,
                                                "problem": f"critic unavailable: {ex}", "suggested_fix": ""}],
                 "follow_up_tasks": []}
        serious = [i for i in c["issues"] if i["severity"] in ("blocker", "major")]
        approved = c["approved"] and not auto and not serious
        rev = state.get("revision", 0)
        max_rev = 1 if (state.get("exploration") or {}).get("complexity") == "lookup" else S.max_revisions
        all_issues = auto + c["issues"]
        if approved:
            return Command(goto="report", update={"critique": c, "auto_issues": auto, "unresolved": []})
        if rev >= max_rev:
            unresolved = [f"{i['problem']}" for i in auto + serious]
            return Command(goto="report", update={"critique": c, "auto_issues": auto, "unresolved": unresolved})

        feedback = "\n".join(f"- [{i['severity']}] finding {i.get('finding_index')}: {i['problem']} "
                             f"-> {i['suggested_fix']}" for i in all_issues)
        new = [TaskSpec.model_validate(t) for t in c["follow_up_tasks"]]
        errs = validate_plan(new, set(state["task_order"]), S.max_tasks)
        if errs:  # drop invalid follow-ups rather than derail the run
            new = [t for t in new if not validate_plan([t], set(state["task_order"]) | {x.id for x in new if x is not t}, S.max_tasks)]
        msgs = [{"sender": "critic", "recipient": "data_analyst", "kind": "critique", "content": feedback[:1500]}]
        base = {"critique": c, "auto_issues": auto, "revision": rev + 1, "critic_feedback": feedback}
        if new:
            msgs.append({"sender": "critic", "recipient": "all", "kind": "request",
                         "content": "Follow-up tasks: " + "; ".join(f"{t.id}: {t.objective}" for t in new)})
            return Command(goto="dispatch", update={**base, "bus": msgs,
                                                    "tasks": {t.id: _task(t, "critic") for t in new},
                                                    "task_order": [t.id for t in new]})
        return Command(goto="synthesize", update={**base, "bus": msgs})

    def report(state):
        from ads.report.render import render_report

        arts = state["artifacts"]
        charts = {i: a["chart_spec"]["title"] for i, a in arts.items() if a["agent"] == "viz" and a["status"] == "ok"}
        unresolved = list(state.get("unresolved", []))
        try:
            draft = reporter.write_report(llm, state["question"], state["synthesis"], state.get("critique"),
                                          charts, unresolved).model_dump()
        except LLMError as ex:  # never lose a finished analysis: assemble the report without the LLM
            draft = fallback_report(state["question"], state["synthesis"], charts,
                                    unresolved + [f"The report agent failed ({str(ex)[:160]}); this report was assembled automatically from the findings."])
            unresolved.append("report agent failed")
        # unresolved review issues are always disclosed, whatever the report agent wrote
        lim = draft.setdefault("limitations", [])
        lim += [u for u in unresolved if u != "report agent failed" and u not in lim]
        status = "completed" if not unresolved else "completed_with_issues"
        path = render_report(ctx, {**state, "report": draft, "status": status})
        return {"report": draft, "report_path": str(path), "status": status}

    # ------------------------------------------------------------------ wiring
    # node-level retry for unexpected transient errors only; LLM timeouts are already retried
    # inside the client and then surface as task failures, so they must not be multiplied here
    retry = RetryPolicy(max_attempts=2, initial_interval=2.0, backoff_factor=2.0,
                        retry_on=lambda e: not isinstance(e, LLMError) and "Timeout" not in type(e).__name__)
    g = StateGraph(AnalysisState)
    g.add_node("profile", traced("profile", profile))
    g.add_node("explore", traced("explore", explore), destinations=("plan", END), retry_policy=retry)
    g.add_node("plan", traced("plan", plan), destinations=("dispatch", END), retry_policy=retry)
    g.add_node("dispatch", traced("dispatch", dispatch),
               destinations=("sql_generate", "python_agent", "viz_agent", "synthesize"))
    g.add_node("sql_generate", traced("sql_generate", sql_generate, task_node=True),
               destinations=("approval", "sql_execute", "sql_generate", "dispatch"), retry_policy=retry)
    g.add_node("approval", traced("approval", approval), destinations=("sql_execute", "dispatch"))
    g.add_node("sql_execute", traced("sql_execute", sql_execute, task_node=True), destinations=("dispatch", "sql_generate"))
    g.add_node("python_agent", traced("python_agent", python_agent, task_node=True), destinations=("dispatch",), retry_policy=retry)
    g.add_node("viz_agent", traced("viz_agent", viz_agent, task_node=True), destinations=("dispatch",), retry_policy=retry)
    g.add_node("synthesize", traced("synthesize", synthesize), destinations=("critic", END), retry_policy=retry)
    g.add_node("critic", traced("critic", critic_node), destinations=("report", "dispatch", "synthesize"),
               retry_policy=retry)
    g.add_node("report", traced("report", report), retry_policy=retry)
    g.add_edge(START, "profile")
    g.add_edge("profile", "explore")
    g.add_edge("report", END)
    return g.compile(checkpointer=checkpointer)
