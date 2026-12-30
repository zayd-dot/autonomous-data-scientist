"""Critic agent — validates conclusions before anything reaches the report.

Two layers:
  1. Deterministic checks (cannot be talked out of): every finding must cite
     successful evidence, and every number in a claim must be traceable to a value
     in the cited evidence (catches hallucinated / mentally-computed figures).
  2. LLM review: logic, metric definitions, like-for-like comparisons, join
     fan-out, causation vs correlation, hypotheses left untested.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from ads.agents.schemas import Critique
from ads.llm.base import LLMClient

_NUM = re.compile(
    r"(?<![A-Za-z0-9_.])([-+−]?)\$?(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?([eE][-+−]?\d+)?\s*"
    r"(%|pp\b|percentage points|[kK]\b|[mM]\b|[bB]n?\b|million\b|billion\b|thousand\b)?"
)
_MULT = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6, "b": 1e9, "bn": 1e9, "billion": 1e9}


@dataclass
class ClaimNumber:
    text: str
    value: float
    decimals: int
    multiplier: float
    percent: bool


def extract_numbers(text: str) -> list[ClaimNumber]:
    out = []
    for m in _NUM.finditer(text):
        sign, whole, frac, expo, suffix = m.groups()
        frac = frac or ""
        v = float(whole.replace(",", "") + frac + (expo or "").replace("−", "-"))
        if expo:  # scientific notation (p-values): compare with 5 % relative tolerance
            out.append(ClaimNumber(m.group(0).strip(), -v if sign in ("-", "−") else v, -1, 1.0, False))
            continue
        suffix = (suffix or "").lower().strip()
        mult = _MULT.get(suffix, 1.0)
        pct = suffix in ("%", "pp", "percentage points")
        if not suffix and not frac:
            iv = int(v)
            if 1990 <= iv <= 2100 or iv < 13:  # years, months, quarters, small counts
                continue
        if sign in ("-", "−"):
            v = -v
        out.append(ClaimNumber(m.group(0).strip(), v * mult, len(frac) - 1 if frac else 0, mult, pct))
    return out


def _evidence_numbers(art: dict) -> list[float]:
    nums: list[float] = []
    if art.get("data_path") and Path(art["data_path"]).exists():
        df = pd.read_parquet(art["data_path"])
        num = df.select_dtypes("number")
        nums.extend(float(x) for x in num.to_numpy().ravel()[:200_000] if pd.notna(x))
    def walk(v):
        if isinstance(v, bool):
            return
        if isinstance(v, (int, float)) and not (isinstance(v, float) and math.isnan(v)):
            nums.append(float(v))
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
    walk(art.get("result"))
    return nums


def number_supported(n: ClaimNumber, evidence: list[float]) -> bool:
    shown = abs(n.value)
    # tolerance = half a unit of the displayed precision, plus 0.5 % relative slack
    if n.decimals < 0:  # scientific notation
        tol = 0.05 * shown
    else:
        tol = max(0.5 * (10 ** -n.decimals) * n.multiplier, 0.005 * shown, 1e-12)
    cands = [shown, shown / 100] if n.percent else [shown]
    for e in evidence:
        ae = abs(e)
        for c in cands:
            t = tol / 100 if (n.percent and c != shown) else tol
            if abs(ae - c) <= t:
                return True
    return False


def deterministic_checks(synthesis: dict, artifacts: dict[str, dict], question: str) -> list[dict]:
    issues = []
    q_nums = {round(abs(n.value), 6) for n in extract_numbers(question)}
    cache: dict[str, list[float]] = {}
    for i, f in enumerate(synthesis["findings"]):
        ev = f["evidence"]
        bad = [e for e in ev if e not in artifacts]
        failed = [e for e in ev if e in artifacts and artifacts[e]["status"] != "ok"]
        if bad:
            issues.append({"severity": "blocker", "finding_index": i, "check": "evidence_exists",
                           "problem": f"cites unknown evidence {bad}", "suggested_fix": "cite real task ids"})
        if failed:
            issues.append({"severity": "blocker", "finding_index": i, "check": "evidence_ok",
                           "problem": f"cites failed task(s) {failed}", "suggested_fix": "drop or re-run"})
        pool: list[float] = []
        for e in ev:
            if e in artifacts and artifacts[e]["status"] == "ok":
                if e not in cache:
                    cache[e] = _evidence_numbers(artifacts[e])
                pool += cache[e]
        unsupported = [n.text for n in extract_numbers(f["claim"])
                       if round(abs(n.value), 6) not in q_nums and not number_supported(n, pool)]
        if unsupported:
            issues.append({"severity": "blocker", "finding_index": i, "check": "numbers_traceable",
                           "problem": f"number(s) {unsupported} not found in cited evidence {ev}",
                           "suggested_fix": "use the exact figures from the evidence, or add a task that computes them"})
    return issues


SYSTEM = """You are the Critic agent. You review an analysis before it is reported.
Check rigorously:
- Does each finding actually follow from its cited evidence (read the SQL/code)?
- Metric correctness (revenue definition, filters, date boundaries, double counting from joins).
- Like-for-like comparisons (seasonality: is period-over-period confounded? use YoY when relevant).
- Causation vs correlation — is the language appropriately hedged?
- Are important hypotheses untested, or is a stated driver not quantified?
- Do the drivers plausibly explain the size of the headline change?
Automated checks have already run; their issues are listed and are binding.
Approve only if there are no blocker/major issues. When evidence is missing, propose
follow_up_tasks (new unique ids, same TaskSpec format as the planner; inputs may
reference existing task ids). Do not request work that is already done."""


def review(llm: LLMClient, question: str, synthesis: dict, evidence: str, auto_issues: list[dict],
           existing_ids: list[str]) -> Critique:
    user = (f"Business question:\n{question}\n\nSynthesis under review:\n{json.dumps(synthesis, indent=2)}\n\n"
            f"Automated check issues:\n{json.dumps(auto_issues, indent=2) if auto_issues else 'none'}\n\n"
            f"Existing task ids: {existing_ids}\n\nEvidence (with SQL/code):\n{evidence}")
    return llm.structured("critic", SYSTEM, user, Critique)
