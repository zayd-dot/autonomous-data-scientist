"""Execution tracing: per-node spans written to ``trace.jsonl`` in the run folder,
plus optional Langfuse integration (enabled when LANGFUSE_* env vars are set)."""

from __future__ import annotations

import json
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from ads.llm.base import CostTracker


class Tracer:
    def __init__(self, run_dir: Path, tracker: CostTracker):
        self.path = run_dir / "trace.jsonl"
        self.tracker = tracker
        self.spans: list[dict] = []
        self._lock = threading.Lock()
        self.t0 = time.perf_counter()

    @contextmanager
    def span(self, name: str, **attrs):
        start = time.perf_counter()
        before = self.tracker.totals()
        rec = {"name": name, "start_s": round(start - self.t0, 3), **attrs}
        try:
            yield rec
            rec.setdefault("status", "ok")
        except BaseException as e:
            # LangGraph uses an exception to implement interrupt(); that is not a failure
            rec["status"] = "interrupted" if type(e).__name__ == "GraphInterrupt" else "error"
            if rec["status"] == "error":
                rec["error"] = f"{type(e).__name__}: {e}"[:500]
            raise
        finally:
            after = self.tracker.totals()
            rec["duration_s"] = round(time.perf_counter() - start, 3)
            rec["llm_calls"] = after["llm_calls"] - before["llm_calls"]
            rec["tokens"] = after["total_tokens"] - before["total_tokens"]
            rec["cost_usd"] = round(after["cost_usd"] - before["cost_usd"], 6)
            if os.environ.get("ADS_PROGRESS", "").lower() in {"1", "true", "yes"}:
                task = f" [{rec['task']}]" if rec.get("task") else ""
                tok = f" · {rec['tokens']:,} tok" if rec["tokens"] else ""
                mark = {"ok": "✓", "interrupted": "⏸", "error": "✗"}.get(rec["status"], "?")
                print(f"{time.strftime('%H:%M:%S')} {mark} {name}{task} {rec['duration_s']:.1f}s{tok}", flush=True)
            with self._lock:
                self.spans.append(rec)
                with self.path.open("a") as f:
                    f.write(json.dumps(rec, default=str) + "\n")


def langfuse_callbacks(session_id: str | None = None) -> list:
    """Return a Langfuse LangChain callback handler if Langfuse is configured."""
    if not (os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY")):
        return []
    try:
        from langfuse.langchain import CallbackHandler  # langfuse >= 3
    except ImportError:
        try:
            from langfuse.callback import CallbackHandler  # langfuse 2.x
        except ImportError:
            return []
    try:
        return [CallbackHandler()]
    except Exception:  # never let observability break a run
        return []
