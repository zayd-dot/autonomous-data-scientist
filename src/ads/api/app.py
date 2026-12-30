"""FastAPI service.

POST /runs                      start an analysis (runs in the background)
GET  /runs/{id}                 status, pending approval, answer, usage
POST /runs/{id}/approval        approve / deny a sensitive query and resume the graph
GET  /runs/{id}/report          the HTML report
GET  /runs/{id}/manifest        reproducibility manifest (SQL, code, hashes, cost)
GET  /runs/{id}/trace           per-node execution trace
GET  /graph                     the workflow as Mermaid
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from dataclasses import asdict
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from pydantic import BaseModel, Field

from ads import __version__
from ads.graph.engine import Engine, RunResult


class RunRequest(BaseModel):
    question: str = Field(min_length=5, examples=[
        "Analyze our sales data, identify the main reasons for the decline in revenue in H2 2025, and recommend actions."])
    auto_approve: bool | None = Field(default=None, description="Override the approval policy for this run.")


class ApprovalRequest(BaseModel):
    approved: bool
    comment: str = ""
    reviewer: str = "api-user"


def create_app(engine: Engine | None = None) -> FastAPI:
    app = FastAPI(title="Autonomous AI Data Scientist", version=__version__,
                  description="Multi-agent analytics: question in, validated & reproducible report out.")
    state: dict = {"engine": engine, "runs": {}, "lock": threading.Lock()}

    def eng() -> Engine:
        if state["engine"] is None:
            state["engine"] = Engine()
        return state["engine"]

    def _set(rid: str, /, **kw) -> None:
        with state["lock"]:
            state["runs"].setdefault(rid, {}).update(kw)

    def _store(r: RunResult) -> None:
        _set(r.run_id, **asdict(r), updated_at=time.time())

    def _bg(fn, *args) -> None:
        def target():
            try:
                _store(fn(*args))
            except Exception as e:  # noqa: BLE001
                _set(args[0] if isinstance(args[0], str) and args[0] in state["runs"] else "unknown",
                     status="failed", error=f"{type(e).__name__}: {e}")
        threading.Thread(target=target, daemon=True).start()

    @app.get("/health")
    def health():
        return {"status": "ok", "version": __version__}

    @app.post("/runs", status_code=202)
    def start(req: RunRequest):
        run_id = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        _set(run_id, run_id=run_id, status="running", question=req.question, created_at=time.time())

        def go(rid=run_id):
            return eng().start(req.question, rid, req.auto_approve)
        _bg(lambda rid: go(rid), run_id)
        return {"run_id": run_id, "status": "running", "links": _links(run_id)}

    @app.get("/runs")
    def list_runs():
        return [{k: v.get(k) for k in ("run_id", "status", "question")} for v in state["runs"].values()]

    @app.get("/runs/{run_id}")
    def get_run(run_id: str):
        r = state["runs"].get(run_id)
        if not r:
            raise HTTPException(404, "unknown run")
        return {**r, "links": _links(run_id)}

    @app.post("/runs/{run_id}/approval", status_code=202)
    def approve(run_id: str, req: ApprovalRequest):
        r = state["runs"].get(run_id)
        if not r:
            raise HTTPException(404, "unknown run")
        if r.get("status") != "awaiting_approval":
            raise HTTPException(409, f"run is {r.get('status')}, not awaiting approval")
        _set(run_id, status="running", pending_approval=None)
        _bg(lambda rid: eng().resume(rid, req.approved, req.comment, req.reviewer), run_id)
        return {"run_id": run_id, "status": "running"}

    def _file(run_id: str, name: str) -> Path:
        r = state["runs"].get(run_id)
        if not r or not r.get("run_dir"):
            raise HTTPException(404, "unknown run")
        p = Path(r["run_dir"]) / name
        if not p.exists():
            raise HTTPException(404, f"{name} not available yet")
        return p

    @app.get("/runs/{run_id}/report", response_class=HTMLResponse)
    def report(run_id: str):
        return FileResponse(_file(run_id, "report.html"), media_type="text/html")

    @app.get("/runs/{run_id}/manifest")
    def manifest(run_id: str):
        return json.loads(_file(run_id, "manifest.json").read_text())

    @app.get("/runs/{run_id}/trace")
    def trace(run_id: str):
        return [json.loads(ln) for ln in _file(run_id, "trace.jsonl").read_text().splitlines() if ln]

    @app.get("/graph", response_class=PlainTextResponse)
    def graph():
        return eng().mermaid()

    return app


def _links(run_id: str) -> dict:
    b = f"/runs/{run_id}"
    return {"self": b, "approval": f"{b}/approval", "report": f"{b}/report", "manifest": f"{b}/manifest",
            "trace": f"{b}/trace"}


app = create_app()
