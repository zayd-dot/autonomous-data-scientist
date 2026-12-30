"""Run lifecycle: start a run, pause on human approval, resume, inspect."""

from __future__ import annotations

import threading
import time
import traceback
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from ads.config import Settings
from ads.data.warehouse import Warehouse, get_warehouse
from ads.graph.build import RunContext, build_graph
from ads.llm.base import CostTracker, LLMClient
from ads.llm.providers import build_llm
from ads.report.render import write_failure_manifest
from ads.tracing import Tracer, langfuse_callbacks


@dataclass
class RunResult:
    run_id: str
    status: str  # completed | completed_with_issues | awaiting_approval | failed
    run_dir: str
    report_path: str | None = None
    pending_approval: dict | None = None
    answer: dict | None = None
    usage: dict = field(default_factory=dict)
    error: str | None = None
    duration_s: float = 0.0


class Engine:
    """Owns the checkpointer and one compiled graph per run."""

    def __init__(self, settings: Settings | None = None,
                 llm_factory: Callable[[Settings, CostTracker], LLMClient] | None = None,
                 warehouse: Warehouse | None = None, checkpointer=None):
        self.settings = settings or Settings.from_env()
        self.llm_factory = llm_factory or (lambda s, t: build_llm(s, t))
        self.warehouse = warehouse or get_warehouse(self.settings)
        self.checkpointer = checkpointer or InMemorySaver()
        self._runs: dict[str, tuple[RunContext, Any]] = {}
        self._lock = threading.Lock()

    def _config(self, run_id: str) -> dict:
        return {"configurable": {"thread_id": run_id}, "recursion_limit": 300,
                "callbacks": langfuse_callbacks(run_id), "run_name": "autonomous-data-scientist",
                "metadata": {"run_id": run_id, "langfuse_session_id": run_id}}

    def create(self, run_id: str | None = None, auto_approve: bool | None = None) -> RunContext:
        run_id = run_id or time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        run_dir = self.settings.runs_path / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        tracker = CostTracker()
        settings = self.settings if auto_approve is None else self.settings.with_(auto_approve=auto_approve)
        ctx = RunContext(run_id=run_id, run_dir=run_dir, settings=settings,
                         llm=self.llm_factory(settings, tracker), tracker=tracker,
                         tracer=Tracer(run_dir, tracker), warehouse=self.warehouse)
        graph = build_graph(ctx, self.checkpointer)
        with self._lock:
            self._runs[run_id] = (ctx, graph)
        return ctx

    def start(self, question: str, run_id: str | None = None, auto_approve: bool | None = None) -> RunResult:
        ctx = self.create(run_id, auto_approve)
        init = {"run_id": ctx.run_id, "question": question, "run_dir": str(ctx.run_dir), "status": "running"}
        return self._drive(ctx.run_id, init)

    def resume(self, run_id: str, approved: bool, comment: str = "", by: str = "human") -> RunResult:
        return self._drive(run_id, Command(resume={"approved": approved, "comment": comment, "by": by}))

    def _drive(self, run_id: str, payload) -> RunResult:
        ctx, graph = self._runs[run_id]
        cfg = self._config(run_id)
        try:
            out = graph.invoke(payload, cfg)
        except Exception as e:  # unrecoverable: persist what we have
            state = graph.get_state(cfg).values
            state = {**state, "status": "failed", "error": f"{type(e).__name__}: {e}"}
            try:
                write_failure_manifest(ctx, state)
            except Exception:
                pass
            (ctx.run_dir / "error.txt").write_text(traceback.format_exc())
            return RunResult(run_id, "failed", str(ctx.run_dir), error=state["error"],
                             usage=ctx.tracker.totals(), duration_s=round(time.perf_counter() - ctx.tracer.t0, 2))
        return self._result(ctx, out)

    def _result(self, ctx: RunContext, out: dict) -> RunResult:
        dur = round(time.perf_counter() - ctx.tracer.t0, 2)
        if out.get("__interrupt__"):
            return RunResult(ctx.run_id, "awaiting_approval", str(ctx.run_dir),
                             pending_approval=out["__interrupt__"][0].value, usage=ctx.tracker.totals(),
                             duration_s=dur)
        syn = out.get("synthesis") or {}
        status = out.get("status", "failed")
        if status == "failed":
            write_failure_manifest(ctx, out)
        return RunResult(ctx.run_id, status, str(ctx.run_dir), report_path=out.get("report_path"),
                         answer={"text": syn.get("direct_answer"), "value": syn.get("answer_value"),
                                 "label": syn.get("answer_label")} if syn else None,
                         usage=ctx.tracker.totals(), error=out.get("error"), duration_s=dur)

    def state(self, run_id: str) -> dict:
        _, graph = self._runs[run_id]
        return graph.get_state(self._config(run_id)).values

    def has(self, run_id: str) -> bool:
        return run_id in self._runs

    def mermaid(self) -> str:
        ctx = self.create("_diagram")
        return self._runs.pop("_diagram")[1].get_graph().draw_mermaid() if ctx else ""

