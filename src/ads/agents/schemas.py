"""Structured-output contracts between agents.

Every agent hand-off is a validated Pydantic object, never free text. This is what
makes the workflow testable, replayable and auditable.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

AgentName = Literal["sql", "python", "viz"]


# ---------------------------------------------------------------- Data Analyst (explore)
class Hypothesis(BaseModel):
    statement: str = Field(description="A falsifiable explanation for the business question.")
    how_to_test: str = Field(description="Which tables/metrics/cuts would confirm or reject it.")


class Exploration(BaseModel):
    complexity: Literal["lookup", "analysis"] = Field(
        default="analysis",
        description="lookup = one fact/number/category answerable with 1-2 queries; analysis = explaining causes, comparing drivers, recommendations.")
    observations: list[str] = Field(description="Facts about the data relevant to the question (schema, grain, date coverage, join keys).")
    metric_definition: str = Field(description="Exact definition of the key metric, e.g. revenue = SUM(quantity * unit_price).")
    hypotheses: list[Hypothesis] = Field(min_length=1, max_length=8)


# ---------------------------------------------------------------- Planner
class TaskSpec(BaseModel):
    id: str = Field(description="Short unique id, e.g. 't1'.")
    agent: AgentName
    objective: str = Field(description="What this task must produce, specific enough to execute without context.")
    inputs: list[str] = Field(default_factory=list, description="Ids of upstream tasks whose outputs this task consumes.")
    hypothesis: str = Field(default="", description="Which hypothesis this task tests, if any.")


class Plan(BaseModel):
    restated_question: str
    tasks: list[TaskSpec] = Field(min_length=1)


# ---------------------------------------------------------------- SQL / Python / Viz agents
class SQLQuery(BaseModel):
    sql: str = Field(min_length=10, description="A single read-only SELECT statement.")
    rationale: str = Field(description="One sentence on why this query answers the task.")


class PythonCode(BaseModel):
    code: str = Field(min_length=10, description="Python using pandas/numpy/scipy. Inputs in `dfs[task_id]`. Must assign `result`.")
    rationale: str


class ChartSpec(BaseModel):
    chart_type: Literal["line", "bar", "barh", "stacked_bar", "scatter"]
    source: str = Field(description="Id of the task whose table is plotted.")
    x: str
    y: list[str] = Field(min_length=1, max_length=8, description="Numeric columns in the SAME unit (one y-axis only).")
    series: str | None = Field(default=None, description="Optional long-format grouping column (then y has one column).")
    title: str
    x_label: str | None = None
    y_label: str | None = None


# ---------------------------------------------------------------- Data Analyst (synthesize)
class Finding(BaseModel):
    claim: str = Field(min_length=10, description="One quantified statement. Every number must come from the cited evidence.")
    evidence: list[str] = Field(min_length=1, description="Task ids whose outputs support the claim.")
    confidence: Literal["high", "medium", "low"]


class Synthesis(BaseModel):
    direct_answer: str = Field(min_length=15, description="Two-to-four sentence answer to the question.")
    answer_value: float | None = Field(default=None, description="Single headline number, if the question asks for one.")
    answer_label: str | None = Field(default=None, description="Single headline category (e.g. a region name), if the question asks for one.")
    findings: list[Finding] = Field(min_length=1, max_length=8)


# ---------------------------------------------------------------- Critic
class Issue(BaseModel):
    severity: Literal["blocker", "major", "minor"]
    finding_index: int | None = Field(default=None, description="0-based index into findings, if applicable.")
    problem: str
    suggested_fix: str


class Critique(BaseModel):
    approved: bool
    issues: list[Issue] = Field(default_factory=list)
    follow_up_tasks: list[TaskSpec] = Field(default_factory=list, description="New tasks needed to resolve blockers. Use fresh ids.")


# ---------------------------------------------------------------- Report
class Recommendation(BaseModel):
    action: str
    rationale: str = Field(description="Tie back to specific findings.")
    expected_impact: str
    priority: Literal["P1", "P2", "P3"]
    owner: str = Field(default="", description="Function that should own it, e.g. Sales, Pricing, Marketing.")


class ReportSection(BaseModel):
    heading: str
    body: str = Field(description="Markdown paragraph(s). Cite evidence inline as [t3].")
    chart: str | None = Field(default=None, description="Id of a viz task to embed below this section.")


class ReportDraft(BaseModel):
    title: str = Field(min_length=5)
    executive_summary: str = Field(min_length=30)
    sections: list[ReportSection] = Field(min_length=1)
    recommendations: list[Recommendation] = Field(min_length=1)
    limitations: list[str] = Field(default_factory=list)
