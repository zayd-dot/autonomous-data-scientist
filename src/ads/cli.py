"""Command line interface.

  ads seed                      generate the synthetic warehouse (DuckDB or Postgres)
  ads ask "question"            run the multi-agent analysis (interactive approvals)
  ads baseline "question"       run the single-agent baseline
  ads reproduce runs/<id>       re-execute a run without an LLM and verify hashes
  ads benchmark                 multi-agent vs single-agent on tasks with known answers
  ads serve                     start the FastAPI service
  ads graph                     print the LangGraph as Mermaid
"""

from __future__ import annotations

import argparse
import sys

from ads.config import Settings


def _print_result(r) -> None:
    print(f"\nstatus      : {r.status}")
    print(f"run dir     : {r.run_dir}")
    if r.report_path:
        print(f"report      : {r.report_path}")
    if r.answer and r.answer.get("text"):
        print(f"answer      : {r.answer['text']}")
    u = r.usage
    if u:
        est = " (estimated)" if u.get("estimated") else ""
        print(f"usage       : {u['llm_calls']} LLM calls, {u['total_tokens']:,} tokens{est}, ${u['cost_usd']:.4f}")
    print(f"duration    : {r.duration_s}s")
    if r.error:
        print(f"error       : {r.error}")


def cmd_seed(args, s: Settings) -> None:
    from ads.data.synth import generate, write_outputs
    from ads.data.warehouse import get_warehouse

    res = generate(seed=args.seed, n_customers=args.customers)
    write_outputs(res, "data")
    wh = get_warehouse(s)
    wh.load(res.tables)
    print(f"Seeded {s.warehouse} warehouse:")
    for k, v in res.tables.items():
        print(f"  {k:16s} {len(v):>7,} rows")
    print(f"fingerprint: {wh.fingerprint()}\nground truth: data/ground_truth.json")


def cmd_ask(args, s: Settings) -> None:
    from ads.graph.engine import Engine

    eng = Engine(s.with_(auto_approve=args.auto_approve or s.auto_approve))
    r = eng.start(args.question)
    while r.status == "awaiting_approval":
        p = r.pending_approval
        print("\n" + "=" * 72 + "\nHUMAN APPROVAL REQUIRED")
        print(f"task      : {p['task_id']} — {p['objective']}")
        print(f"reason    : {'; '.join(p['reasons'])}")
        print("sql       :\n" + "\n".join("    " + ln for ln in p["sql"].splitlines()))
        ans = input("Approve this query? [y/N] ").strip().lower() if sys.stdin.isatty() else "n"
        comment = input("Comment (optional): ").strip() if sys.stdin.isatty() else "non-interactive: denied"
        r = eng.resume(r.run_id, ans in ("y", "yes"), comment)
    _print_result(r)


def cmd_baseline(args, s: Settings) -> None:
    from ads.baseline.single_agent import run_single_agent

    r = run_single_agent(args.question, s)
    _print_result(r)


def cmd_reproduce(args, s: Settings) -> None:
    from ads.data.warehouse import get_warehouse
    from ads.reproduce import reproduce

    out = reproduce(args.run_dir, get_warehouse(s))
    for t in out["tasks"]:
        print(f"  {t['id']:5s} {t['agent']:7s} {t['result']}")
    print(f"\nsame data: {out['same_data']} ({out['data_fingerprint_now']})")
    print(f"{out['identical']}/{out['checked']} SQL/Python outputs reproduced bit-identically")
    sys.exit(0 if out["identical"] == out["checked"] and out["same_data"] else 1)


def cmd_benchmark(args, s: Settings) -> None:
    from ads.benchmark import run_benchmark

    run_benchmark(s, tasks_path=args.tasks, systems=args.systems.split(","), limit=args.limit,
                  out_dir=args.out)


def cmd_serve(args, s: Settings) -> None:
    import uvicorn

    uvicorn.run("ads.api.app:app", host=args.host, port=args.port)


def cmd_graph(args, s: Settings) -> None:
    from ads.graph.engine import Engine

    print(Engine(s.with_(llm_provider="replay")).mermaid())


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="ads", description="Autonomous AI Data Scientist")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("seed"); p.add_argument("--seed", type=int, default=7); p.add_argument("--customers", type=int, default=2200)
    p = sub.add_parser("ask"); p.add_argument("question"); p.add_argument("--auto-approve", action="store_true")
    p = sub.add_parser("baseline"); p.add_argument("question")
    p = sub.add_parser("reproduce"); p.add_argument("run_dir")
    p = sub.add_parser("benchmark")
    p.add_argument("--tasks", default="benchmarks/tasks.json")
    p.add_argument("--systems", default="multi_agent,single_agent")
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--out", default="benchmarks/results")
    p = sub.add_parser("serve"); p.add_argument("--host", default="0.0.0.0"); p.add_argument("--port", type=int, default=8000)
    sub.add_parser("graph")
    args = ap.parse_args(argv)
    s = Settings.from_env()
    {"seed": cmd_seed, "ask": cmd_ask, "baseline": cmd_baseline, "reproduce": cmd_reproduce,
     "benchmark": cmd_benchmark, "serve": cmd_serve, "graph": cmd_graph}[args.cmd](args, s)


if __name__ == "__main__":
    main(sys.argv[1:])
