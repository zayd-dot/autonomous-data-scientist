"""Shared, checkpointed graph state. Everything here is JSON-serialisable so a run can
be paused (human approval), persisted, inspected and resumed."""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict


def merge(a: dict | None, b: dict | None) -> dict:
    """Reducer: shallow-merge dict updates (task-id keyed maps)."""
    out = dict(a or {})
    for k, v in (b or {}).items():
        out[k] = {**out.get(k, {}), **v} if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


class AgentMessage(TypedDict):
    sender: str
    recipient: str  # agent name or "all"
    kind: str  # handoff | critique | request | approval | failure
    content: str


class AnalysisState(TypedDict, total=False):
    run_id: str
    question: str
    run_dir: str
    status: str

    profile: str
    exploration: dict
    restated_question: str

    # task_id -> {id, agent, objective, inputs, hypothesis, status, attempts, history, origin}
    tasks: Annotated[dict[str, dict], merge]
    task_order: Annotated[list[str], operator.add]
    current_task: str | None

    # task_id -> artifact (see graph/build.py::_artifact)
    artifacts: Annotated[dict[str, dict], merge]
    pending_sql: dict | None

    # agent-to-agent message bus (blackboard)
    bus: Annotated[list[AgentMessage], operator.add]
    approvals: Annotated[list[dict], operator.add]

    synthesis: dict | None
    synthesis_history: Annotated[list[dict], operator.add]
    critique: dict | None
    auto_issues: list[dict]
    revision: int
    critic_feedback: str
    unresolved: list[str]

    report: dict | None
    report_path: str
    error: str
    extra: dict[str, Any]
