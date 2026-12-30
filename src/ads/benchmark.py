"""Benchmark: multi-agent workflow vs single-agent baseline on questions with known
answers. Measures analytical correctness, SQL execution reliability, latency,
tokens and cost, and writes a Markdown + JSON report with charts."""

from __future__ import annotations

import json
import re
import statistics
import time
from pathlib import Path

import pandas as pd

from ads.agents.critic import extract_numbers
from ads.config import Settings
from ads.data.warehouse import get_warehouse
from ads.tools.charts import render_chart

FORMAT_HINT = {
    "number": " Give the single headline number as answer_value (no units, percentages as e.g. -5.7).",
    "label": " Give the single headline category as answer_label.",
}


def _norm(s: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", (s or "").lower())


def _to_float(v) -> float | None:
    """Models sometimes put text in the number field ('result', '13.7M', '-5.7%')."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    nums = extract_numbers(str(v))
    return nums[0].value if nums else None


def grade(task: dict, gold, answer: dict | None) -> tuple[bool, object]:
    if not answer:
        return False, None
    if task["kind"] == "label":
        pred = answer.get("label") or answer.get("text") or ""
        toks = set(_norm(pred))
        return all(t in toks for t in _norm(str(gold))), pred
    pred = _to_float(answer.get("value"))
    if pred is None:  # fall back to the first number in the answer text
        nums = extract_numbers(str(answer.get("text") or ""))
        pred = nums[0].value if nums else None
    if pred is None:
        return False, answer.get("value")
    g = float(gold)
    tol = max(task.get("abs_tol", 0.0), abs(g) * task.get("rel_tol", 0.0), 1e-9 if task.get("rel_tol") == 0 else 0)
    cands = [float(pred), -float(pred)]  # sign-insensitive: "fell 5.7%" vs "-5.7"
    if "abs_tol" in task:
        cands += [float(pred) * 100, -float(pred) * 100]  # fraction vs percent
    ok = any(abs(c - g) <= tol + 1e-9 for c in cands)
    return ok, pred


def _multi_agent(settings: Settings, question: str, engine_factory=None) -> dict:
    from ads.graph.engine import Engine

    eng = engine_factory() if engine_factory else Engine(settings.with_(auto_approve=True))
    r = eng.start(question)
    st = eng.state(r.run_id) if eng.has(r.run_id) else {}
    sql_tasks = [t for t in st.get("tasks", {}).values() if t["agent"] == "sql"]
    arts = st.get("artifacts", {})
    attempts = sum(max(t.get("attempts", 0), 1) for t in sql_tasks)
    done = sum(1 for t in sql_tasks if arts.get(t["id"], {}).get("status") == "ok")
    errors = attempts - done  # every attempt that did not end in a result (DB error, guard, or bad output)
    fmt = sum(1 for a in arts.values() if "could not obtain a valid" in (a.get("error") or ""))
    fmt += int("could not obtain a valid" in (r.error or ""))
    return {"status": r.status, "answer": r.answer, "usage": r.usage, "duration_s": r.duration_s,
            "sql_queries": attempts, "sql_errors": errors,
            "sql_first_try": sum(1 for t in sql_tasks if arts.get(t["id"], {}).get("status") == "ok" and t.get("attempts") == 1),
            "sql_tasks": len(sql_tasks), "tasks": len(st.get("tasks", {})), "format_failures": fmt,
            "complexity": (st.get("exploration") or {}).get("complexity"),
            "critic_rounds": len(st.get("synthesis_history", [])), "run_dir": r.run_dir, "error": r.error}


def _single_agent(settings: Settings, question: str, llm_factory=None) -> dict:
    from ads.baseline.single_agent import run_single_agent

    r = run_single_agent(question, settings.with_(auto_approve=True), llm=llm_factory() if llm_factory else None)
    s = getattr(r, "stats", {})
    return {"status": r.status, "answer": r.answer, "usage": r.usage, "duration_s": r.duration_s,
            "sql_queries": s.get("sql_queries", 0), "sql_errors": s.get("sql_errors", 0),
            "format_failures": s.get("no_tool_turns", 0) + int("final_answer" in (r.error or "")),
            "tasks": s.get("steps", 0), "critic_rounds": 0, "run_dir": r.run_dir, "error": r.error}


def run_benchmark(settings: Settings, tasks_path: str = "benchmarks/tasks.json",
                  systems: list[str] | None = None, limit: int = 0, out_dir: str = "benchmarks/results",
                  factories: dict | None = None) -> dict:
    systems = systems or ["multi_agent", "single_agent"]
    factories = factories or {}
    spec = json.loads(Path(tasks_path).read_text())
    tasks = spec["tasks"][:limit] if limit else spec["tasks"]
    wh = get_warehouse(settings)
    rows = []
    for t in tasks:
        gold = wh.query(t["gold_sql"]).iloc[0, 0]
        q = t["question"] + FORMAT_HINT[t["kind"]]
        for sysname in systems:
            t0 = time.perf_counter()
            try:
                res = (_multi_agent(settings, q, factories.get("multi_agent")) if sysname == "multi_agent"
                       else _single_agent(settings, q, factories.get("single_agent")))
            except Exception as e:  # noqa: BLE001 - a crashed run is a failed run
                res = {"status": "failed", "answer": None, "usage": {}, "duration_s": round(time.perf_counter() - t0, 2),
                       "sql_queries": 0, "sql_errors": 0, "error": f"{type(e).__name__}: {e}"}
            try:
                ok, pred = grade(t, gold, res.get("answer"))
            except Exception as e:  # noqa: BLE001 - a malformed answer is a wrong answer, not a crash
                ok, pred = False, f"ungradeable: {e}"[:80]
            u = res.get("usage") or {}
            rows.append({"task": t["id"], "difficulty": t["difficulty"], "skills": t["skills"], "system": sysname,
                         "correct": ok, "gold": gold if isinstance(gold, str) else float(gold), "pred": pred,
                         "status": res["status"], "latency_s": res["duration_s"],
                         "tokens": u.get("total_tokens", 0), "cost_usd": u.get("cost_usd", 0.0),
                         "llm_calls": u.get("llm_calls", 0), "sql_queries": res.get("sql_queries", 0),
                         "sql_errors": res.get("sql_errors", 0), "critic_rounds": res.get("critic_rounds", 0),
                         "format_failures": res.get("format_failures", 0), "complexity": res.get("complexity"),
                         "run_dir": res.get("run_dir"), "error": res.get("error")})
            write_results(rows, settings, out_dir, quiet=True)  # keep partial results if a later task crashes
            print(f"{t['id']:24s} {sysname:13s} {'PASS' if ok else 'FAIL'}  gold={gold!s:>14.14}  pred={pred!s:>14.14}"
                  f"  {res['duration_s']:6.1f}s  {u.get('total_tokens', 0):>7,} tok")
    return write_results(rows, settings, out_dir)


def summarize(rows: list[dict]) -> dict:
    out = {}
    for sysname in dict.fromkeys(r["system"] for r in rows):
        rs = [r for r in rows if r["system"] == sysname]
        q = sum(r["sql_queries"] for r in rs)
        out[sysname] = {
            "n": len(rs),
            "accuracy": round(sum(r["correct"] for r in rs) / len(rs), 3),
            "accuracy_by_difficulty": {d: round(sum(r["correct"] for r in rs if r["difficulty"] == d)
                                                / max(1, sum(r["difficulty"] == d for r in rs)), 3)
                                       for d in ("easy", "medium", "hard") if any(r["difficulty"] == d for r in rs)},
            "sql_execution_success": round(1 - sum(r["sql_errors"] for r in rs) / q, 3) if q else None,
            "median_latency_s": round(statistics.median(r["latency_s"] for r in rs), 2),
            "mean_tokens": int(statistics.mean(r["tokens"] for r in rs)),
            "mean_cost_usd": round(statistics.mean(r["cost_usd"] for r in rs), 5),
            "mean_llm_calls": round(statistics.mean(r["llm_calls"] for r in rs), 1),
            "format_failures": sum(r.get("format_failures", 0) for r in rs),
            "cost_per_correct_usd": round(sum(r["cost_usd"] for r in rs) / max(1, sum(r["correct"] for r in rs)), 5),
        }
    return out


def write_results(rows: list[dict], settings: Settings, out_dir: str, quiet: bool = False) -> dict:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    summ = summarize(rows)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    if quiet:  # incremental checkpoint: just the JSON + markdown, no charts, no printing
        payload = {"created_at": stamp, "model": settings.model, "provider": settings.llm_provider,
                   "summary": summ, "rows": rows, "partial": True}
        (out / "partial.json").write_text(json.dumps(payload, indent=2, default=str))
        return payload
    payload = {"created_at": stamp, "model": settings.model, "provider": settings.llm_provider,
               "summary": summ, "rows": rows}
    (out / f"benchmark-{stamp}.json").write_text(json.dumps(payload, indent=2, default=str))

    lines = [f"# Benchmark — multi-agent vs single-agent", "",
             f"Model `{settings.model}` via `{settings.llm_provider}` · {len({r['task'] for r in rows})} tasks · {stamp}", "",
             "SQL success = share of SQL attempts that returned a result. Format failures = LLM replies that did not match the required schema.", "",
             "| System | Accuracy | Easy | Medium | Hard | SQL success | Format failures | Median latency | Mean tokens | Mean cost | Cost / correct |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for s, m in summ.items():
        d = m["accuracy_by_difficulty"]
        sx = "–" if m["sql_execution_success"] is None else f"{m['sql_execution_success']:.0%}"
        lines.append(f"| {s} | **{m['accuracy']:.0%}** | {d.get('easy', '–')} | {d.get('medium', '–')} | {d.get('hard', '–')} | "
                     f"{sx} | {m['format_failures']} | "
                     f"{m['median_latency_s']}s | {m['mean_tokens']:,} | \\${m['mean_cost_usd']:.4f} | \\${m['cost_per_correct_usd']:.4f} |")
    lines += ["", "## Per task", "", "| Task | Difficulty | System | Correct | Gold | Predicted | Latency | Tokens | SQL errors |",
              "|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        g = r["gold"] if isinstance(r["gold"], str) else f"{r['gold']:,.4g}"
        p = r["pred"] if not isinstance(r["pred"], (int, float)) else f"{r['pred']:,.4g}"
        lines.append(f"| {r['task']} | {r['difficulty']} | {r['system']} | {'✅' if r['correct'] else '❌'} | {g} | {p} | "
                     f"{r['latency_s']}s | {r['tokens']:,} | {r['sql_errors']}/{r['sql_queries']} |")

    # charts: accuracy by difficulty, and tokens per task (separate charts — different units)
    acc = pd.DataFrame([{"difficulty": d, "system": s, "accuracy_pct": v * 100}
                        for s, m in summ.items() for d, v in m["accuracy_by_difficulty"].items()])
    tok = pd.DataFrame([{"task": r["task"], "system": r["system"], "tokens": r["tokens"]} for r in rows])
    try:
        render_chart({"chart_type": "bar", "x": "difficulty", "y": ["accuracy_pct"], "series": "system",
                      "title": "Answer accuracy by difficulty", "y_label": "Correct answers (%)", "x_label": ""},
                     acc, out / "accuracy.png")
        render_chart({"chart_type": "barh", "x": "task", "y": ["tokens"], "series": "system",
                      "title": "Tokens per task", "x_label": "Total tokens"}, tok, out / "tokens.png")
        lines += ["", "![accuracy](accuracy.png)", "", "![tokens](tokens.png)"]
    except Exception as e:  # noqa: BLE001
        lines += ["", f"_charts unavailable: {e}_"]
    (out / "latest.md").write_text("\n".join(lines) + "\n")
    head = next(i for i, ln in enumerate(lines) if ln.startswith("| System"))
    print("\n" + "\n".join(lines[: head + 2 + len(summ)]))
    print(f"\nresults: {out / 'latest.md'}")
    return payload
