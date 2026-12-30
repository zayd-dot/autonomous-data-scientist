"""Data Analyst agent — explores the dataset up front (hypotheses) and, once the
evidence is in, synthesises quantified findings."""

from __future__ import annotations

from ads.agents.schemas import Exploration, Synthesis
from ads.llm.base import LLMClient

EXPLORE_SYSTEM = """You are the Data Analyst agent in a multi-agent analytics team.
You receive a business question and a profile of a SQL warehouse (tables, columns,
row counts, value ranges). Before any query is written, you:
1. note the facts that matter (grain of each table, join keys, date coverage, how the key metric is computed),
2. define the key metric precisely in terms of real columns,
3. propose competing, falsifiable hypotheses that would explain the question — cover
   the main business dimensions available (geography, customer segment, product/category,
   price vs volume, channel, marketing, seasonality/trend), and say how to test each.
4. classify the question: `lookup` if it asks for a single fact, number or category that 1-2 queries
   can answer; `analysis` if it asks why something happened, to compare drivers, or for recommendations.
   For a lookup, one or two hypotheses are enough.
Be concrete and use exact table/column names. Do not invent columns."""

SYNTH_SYSTEM = """You are the Data Analyst agent. The team has executed an analysis plan.
Turn the evidence into findings that answer the business question.

Hard rules:
- Every finding cites the task ids that support it in `evidence`.
- Every number you write must appear in the cited evidence (you may round it and use
  k/M suffixes, e.g. 3,071,624 -> 3.07M). NEVER do mental arithmetic: if a number
  is not in the evidence, do not state it.
- Rank drivers by their quantified contribution. Distinguish correlation from causation
  and say when a driver is only correlated.
- Hypotheses the evidence rejected are worth one short finding (it rules them out).
- Fill `answer_value` / `answer_label` when the question asks for a single number/category.
- If a critic gave feedback, fix every issue it raised."""


def explore(llm: LLMClient, question: str, profile: str) -> Exploration:
    user = f"Business question:\n{question}\n\nWarehouse profile:\n{profile}"
    return llm.structured("data_analyst", EXPLORE_SYSTEM, user, Exploration)


def synthesize(llm: LLMClient, question: str, exploration: dict, evidence: str,
               feedback: str = "", bus: str = "") -> Synthesis:
    hyps = "\n".join(f"- {h['statement']}" for h in exploration.get("hypotheses", []))
    user = (f"Business question:\n{question}\n\nMetric definition: {exploration.get('metric_definition', '')}\n"
            f"Hypotheses under test:\n{hyps}\n\nEvidence:\n{evidence}")
    if feedback:
        user += f"\n\nCritic feedback on your previous synthesis (must be addressed):\n{feedback}"
    if bus:
        user += f"\n\n{bus}"
    return llm.structured("data_analyst", SYNTH_SYSTEM, user, Synthesis)
