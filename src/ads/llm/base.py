"""Provider-agnostic LLM interface used by every agent.

Agents only ever call two methods:
  * ``structured(role, system, user, Schema)`` -> validated Pydantic object
  * ``tool_step(role, messages, tools)``       -> one assistant turn with tool calls
Everything else (provider, retries, usage accounting, recording) lives behind it.
"""

from __future__ import annotations

import threading
import time
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from typing import Any, TypeVar

from pydantic import BaseModel

from ads.llm.pricing import cost_usd

T = TypeVar("T", bound=BaseModel)


@dataclass
class Usage:
    role: str
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    latency_s: float
    estimated: bool = False


class CostTracker:
    """Thread-safe ledger of every LLM call in a run."""

    def __init__(self) -> None:
        self._calls: list[Usage] = []
        self._lock = threading.Lock()

    def add(self, u: Usage) -> None:
        with self._lock:
            self._calls.append(u)

    @property
    def calls(self) -> list[Usage]:
        with self._lock:
            return list(self._calls)

    def totals(self) -> dict[str, Any]:
        c = self.calls
        return {
            "llm_calls": len(c),
            "input_tokens": sum(u.input_tokens for u in c),
            "output_tokens": sum(u.output_tokens for u in c),
            "total_tokens": sum(u.input_tokens + u.output_tokens for u in c),
            "cost_usd": round(sum(u.cost_usd for u in c), 6),
            "llm_latency_s": round(sum(u.latency_s for u in c), 3),
            "estimated": any(u.estimated for u in c),
        }

    def by_role(self) -> dict[str, dict[str, float]]:
        out: dict[str, dict[str, float]] = {}
        for u in self.calls:
            r = out.setdefault(u.role, {"calls": 0, "tokens": 0, "cost_usd": 0.0})
            r["calls"] += 1
            r["tokens"] += u.input_tokens + u.output_tokens
            r["cost_usd"] = round(r["cost_usd"] + u.cost_usd, 6)
        return out

    def to_list(self) -> list[dict]:
        return [asdict(u) for u in self.calls]


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict


@dataclass
class AssistantTurn:
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"content": self.content,
                "tool_calls": [{"id": t.id, "name": t.name, "args": t.args} for t in self.tool_calls]}

    @classmethod
    def from_dict(cls, d: dict) -> "AssistantTurn":
        return cls(d.get("content", ""), [ToolCall(**t) for t in d.get("tool_calls", [])])


class LLMError(RuntimeError):
    pass


class LLMClient(ABC):
    model_name: str = "unknown"

    def __init__(self, tracker: CostTracker | None = None):
        self.tracker = tracker or CostTracker()

    @abstractmethod
    def structured(self, role: str, system: str, user: str, schema: type[T]) -> T: ...

    @abstractmethod
    def tool_step(self, role: str, messages: list[dict], tools: list[dict]) -> AssistantTurn: ...

    # helper for subclasses
    def _record(self, role: str, tin: int, tout: int, started: float, estimated: bool = False) -> None:
        self.tracker.add(Usage(
            role=role, model=self.model_name, input_tokens=int(tin), output_tokens=int(tout),
            cost_usd=cost_usd(self.model_name, tin, tout), latency_s=round(time.perf_counter() - started, 3),
            estimated=estimated,
        ))
