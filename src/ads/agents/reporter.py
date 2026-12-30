"""Report agent — writes the executive report from *approved* findings only."""

from __future__ import annotations

import json

from ads.agents.schemas import ReportDraft
from ads.llm.base import LLMClient

SYSTEM = """You are the Report agent. Write a decision-ready analytical report for business
leaders from the approved findings.
- Lead with the answer (executive summary: 3-5 sentences, the headline number first).
- One section per major driver, ordered by impact; cite evidence inline as [t3] and
  embed the most relevant chart via `chart` (a viz task id from the list provided).
- Recommendations: specific, owned, prioritised (P1 = do now), each tied to a finding.
- Do NOT introduce numbers that are not in the findings.
- Limitations: data caveats, correlation-not-causation, and any unresolved critic issues."""


def write_report(llm: LLMClient, question: str, synthesis: dict, critique: dict | None,
                 charts: dict[str, str], unresolved: list[str]) -> ReportDraft:
    user = (f"Business question:\n{question}\n\nApproved synthesis:\n{json.dumps(synthesis, indent=2)}\n\n"
            f"Available charts (id: title):\n" + "\n".join(f"- {k}: {v}" for k, v in charts.items()))
    if unresolved:
        user += "\n\nUnresolved review issues (must appear in limitations):\n- " + "\n- ".join(unresolved)
    if critique and critique.get("issues"):
        minor = [i["problem"] for i in critique["issues"] if i["severity"] == "minor"]
        if minor:
            user += "\n\nMinor reviewer notes:\n- " + "\n- ".join(minor)
    return llm.structured("report_agent", SYSTEM, user, ReportDraft)
