# Autonomous AI Data Scientist: a multi-agent analytics platform

Ask a business question in plain English. A team of specialised agents plans the analysis, writes and repairs SQL, runs statistics in a sandbox, draws charts, checks every number against the data, and produces a report that can be reproduced without an LLM.

```text
"Analyze our sales data, identify the main reasons for the decline in revenue
 in the second half of 2025, and recommend actions."
```

Outputs from this question:

- [Sample report](docs/sample_run/report.md): an offline replay run, 13 tasks, one SQL self-repair, one human approval, two critic rounds, 10/10 outputs reproduced bit-identically.
- [Live run on `qwen2.5:14b`](docs/live_run_qwen2.5-14b/report.md): a local model on a single 16 GB GPU, including the failures it ran into (see [Lessons from running a 14B local model](#lessons-from-running-a-14b-local-model)).

The design treats agents as engineered workflows: typed hand-offs, explicit routing, deterministic guardrails, measured outcomes and a baseline to compare against.

## Architecture

```mermaid
flowchart LR
    Q([Business question]) --> P[Profile<br/>warehouse]
    P --> DA1[Data Analyst<br/>hypotheses + complexity]
    DA1 --> PL[Planner<br/>task DAG]
    PL --> D{Dispatcher}
    D -->|sql| SG[SQL Agent<br/>generate]
    SG -->|AST guard| G{verdict}
    G -->|reject| SG
    G -->|PII| H[/Human approval<br/>interrupt/]
    G -->|allow| SX[Execute<br/>read-only]
    H -->|approved| SX
    SX -->|error| SG
    SX --> D
    D -->|python| PY[Python Agent<br/>sandbox]
    D -->|viz| VZ[Viz Agent<br/>ChartSpec]
    PY --> D
    VZ --> D
    D -->|all done| DA2[Data Analyst<br/>synthesis]
    DA2 --> C{Critic<br/>auto checks + LLM}
    C -->|follow-up tasks| D
    C -->|rewrite| DA2
    C -->|approved| R[Report Agent]
    R --> OUT([report.html, manifest.json, trace.jsonl])
```

| Agent | Responsibility | Output contract |
|---|---|---|
| Planner | Breaks the request into a DAG of typed tasks, one hypothesis per branch | `Plan[TaskSpec]`, validated (ids, dependencies, agent types) |
| Data Analyst | Profiles the schema, classifies the question, proposes hypotheses, later writes the findings | `Exploration`, `Synthesis[Finding]` with cited evidence |
| SQL Agent | One read-only query per task, repaired from database and guard errors | `SQLQuery`, guarded, executed, stored as Parquet |
| Python Agent | Statistics on upstream tables (correlation, decomposition, tests) | `PythonCode`, run in a sandbox |
| Visualization Agent | Picks the chart and states the takeaway | Declarative `ChartSpec`, drawn by a deterministic renderer |
| Critic Agent | Rejects untraceable numbers, logic errors and confounding; requests more work | `Critique` plus binding automated checks |
| Report Agent | Writes the report from approved findings only | `ReportDraft`, rendered to Markdown and self-contained HTML |

Orchestration is a LangGraph `StateGraph` with a checkpointer. Routing uses `Command(goto=...)`, so every decision is explicit and shows up in the trace.

## Engineering decisions

### Correctness

- **A critic with a deterministic layer.** Every number in a finding is parsed (`1.85M`, `-5.7%`, `$3,256,843`, `2.3e-05`) and must match a value in the cited evidence within its displayed precision. The LLM reviewer cannot override this check.
- **No mental arithmetic.** Every figure in the report must come from a task. When one is missing, the critic adds a follow-up task instead of letting the model estimate it.
- **Charts from specs, not code.** The Visualization agent emits a validated `ChartSpec`. A renderer with a colour-blind-safe palette and a single y-axis draws it, so there is no arbitrary plotting code to execute.
- **Adaptive complexity.** Questions are classified as a lookup (one number or category) or an analysis (causes, drivers, recommendations). Lookups get a plan of at most 3 tasks, no charts and one critic revision.

### Safety and governance

- **SQL guard on the sqlglot AST.** Exactly one `SELECT` over known tables is allowed. Writes, DDL, `COPY`, `ATTACH`, `PRAGMA` and file or network functions (`read_csv`, `pg_read_file`, `getenv`, ...) are rejected, and a row cap is applied. Queries also run on a read-only connection with a timeout. When a result hits the cap, agents are told it is truncated.
- **Human in the loop for sensitive data.** Queries that read PII columns pause the graph with `interrupt()`. The state is checkpointed, and the run resumes from the CLI or `POST /runs/{id}/approval`. Approved PII results are stored but kept out of prompts and report previews.
- **Python sandbox.** An AST policy (import allow-list, no dunder access, no file I/O) runs first. The code then executes with restricted builtins and an import hook, in a separate `python -I` process with CPU, memory and file-size limits, a wall-clock timeout and a scrubbed environment.

### Reliability

- **Self-correction loops.** SQL errors and guard rejections go back to the SQL agent, and these loops are visible as graph cycles. Python and chart failures are repaired inside the agent. Every loop has a bounded budget.
- **Failures stay local.** An unexpected error inside a task fails that task only. Its dependents are skipped, the critic is told, and the report lists what could not be tested.
- **A report is always produced.** If revising the findings fails, the last draft is reported and flagged as unapproved. If the report agent fails, the report is assembled from the findings without the LLM.
- **Local-model hardening.** Constrained JSON decoding, per-agent output caps, retries that change temperature and decoding method, and prompt budgets sized to the model's context window. The next section explains why each one exists.

### Observability and reproducibility

- `trace.jsonl` holds one span per node with duration, LLM calls, tokens and cost. Langfuse callbacks attach automatically when `LANGFUSE_*` is set.
- `manifest.json` stores every SQL query, Python script and chart spec, a hash of each output, a data fingerprint, and token and cost totals per agent.
- `ads reproduce runs/<id>` re-executes the analysis without an LLM and verifies every hash.
- Record and replay: `ADS_RECORD_CASSETTE=path` records real LLM responses, and `ADS_LLM_PROVIDER=replay` plays them back for deterministic CI and offline demos.

## Evaluation

[`benchmarks/tasks.json`](benchmarks/tasks.json) contains 12 questions with known answers. They range from simple aggregates to anti-joins, join fan-out traps and statistics. The dataset is synthetic with three planted causes, all starting on 2025-07-01:

1. EMEA Enterprise churn: 45 of 101 accounts stop buying.
2. An Electronics price increase (+18% list price) that cuts demand.
3. Partner-channel marketing spend cut by 65%.

Gold answers are computed by `gold_sql` at benchmark time, so they stay correct if the data is regenerated. The baseline is a single tool-calling agent with the same tools and guardrails but no planner, specialist prompts or critic.

### Results (qwen2.5:14b via Ollama, single 16 GB GPU)

First 8 of the 12 questions (4 easy, 4 medium), one run each:

| System | Correct | Easy | Medium | Median latency | Median tokens |
|---|---|---|---|---|---|
| Multi-agent | **6 / 8** | 4 / 4 | 2 / 4 | 860 s | 48,330 |
| Single agent | 3 / 8 | 1 / 4 | 2 / 4 | 113 s | 5,494 |

![Answer accuracy by difficulty](docs/benchmark/accuracy.png)

**What the multi-agent system gains.** It got every easy question right. The single agent missed five questions: twice it submitted a placeholder in the same turn as its queries, before seeing any result; once it named the wrong channel although its own query showed the right one; once it never made a valid tool call in 16 steps (75 minutes); and once the Ollama server aborted a repetitive answer, an error the baseline does not retry but the multi-agent system does.

**What it costs.** About 8 times the latency and 9 times the tokens at the median. Five of the eight questions were classified as a full analysis although they ask for one number or category, and those took 14 to 23 minutes instead of 2 to 5. Better routing is the most obvious improvement.

**Where it still fails.** It named the wrong EMEA segment (Consumer instead of Enterprise) and gave no answer to the Electronics price question after its first query failed. In both cases the critic did not approve the findings and the run ended as `completed_with_issues`. That status alone does not mean a wrong answer: four of the six correct runs ended the same way.

Eight questions and one run per system is a small sample, and the four hard questions have not been run yet. The run also exposed a bug: SQL with stray closing quotes crashed the guard instead of going back for repair, which cost four tasks across two questions. It is fixed and has a regression test, but these results were measured before the fix. Full output: [docs/benchmark/latest.md](docs/benchmark/latest.md). Run all 12 with `ads benchmark`.

## Lessons from running a 14B local model

The system was first built and tested against replay fixtures, then run end to end on `qwen2.5:14b` (Ollama, a single 16 GB NVIDIA T4). Each failure below happened in a real run and got a fix and a regression test. The run was repeated after every fix except the newest one, the stray-quotes bug.

| Failure observed | Root cause | Fix | Effect |
|---|---|---|---|
| The model replied in prose instead of the required tool call, failing whole tasks | Tool calling is unreliable on 14B models | Constrained decoding (`json_schema` response format), with automatic fallback to tool calling | SQL generation went from 47–131 s per task with failures to about 10–20 s for most queries; long queries can still hit the output cap |
| The run failed at the final synthesis after 26 minutes | Critic and synthesis prompts outgrew the 16k context; Ollama silently cut off the instructions | Evidence is compressed to fit a prompt budget; failed late steps fall back to the last draft | Runs always end with a report |
| One step hung for 15+ minutes | Constrained JSON can loop on whitespace until the context is full | Per-agent output caps (600 to 3,000 tokens) and Ollama's repeat guard treated as a retryable failure | A runaway costs minutes, not the whole run |
| Retries repeated the same failure | Temperature 0 makes retries identical | Retries use temperature 0.4 and alternate between constrained JSON and tool calling | Looping tasks recover on retry |
| A one-hour stall | SDK retries times node retries times a 15-minute timeout | No SDK retries against a local server; a timeout fails one task, not the run | Worst case is bounded |
| A wrong total from the baseline (7.06M instead of 13.71M) | The guard's row cap truncated an unfiltered query without telling the agent | Truncated results carry an explicit warning to every agent | Partial tables can't pass as complete |
| The run crashed on a chart | Odd chart specs raised raw pandas errors | Rendering errors become messages the agent can repair, and a task-level safety net catches anything else | Chart problems cost one chart |
| A SQL task failed with an internal error and no retry | The model left stray quotes after the query, and the guard only caught parse errors, not tokenizer errors | Both are now rejections that go back to the SQL agent | Malformed SQL gets a repair attempt |
| A simple lookup took 19 minutes | Every question got the full hypothesis pipeline | Lookup and analysis routing | The same question now takes about 4 minutes, when it is classified correctly |

The critic's number check also caught real model errors in these runs: two invented figures ("42.66M" and "70%") and a one-digit transcription error (H1 revenue written as 32,349,759.03 instead of 32,349,760.03). None of them reached a report as an approved finding.

A 14B model still writes generic plans and hedged conclusions, and it can misread a result. The live report calls the drop in sales volume significant, while the data shows about -3% from H1 to H2 and the model titled its own chart "Total Quantity Sold Increased Throughout 2025". The run saved in the notebook blames a cut in Online marketing spend, but Online spend rose about 20% and it was Partner spend that fell. The number check verifies figures, not the wording around them or chart titles. Both runs ended as `completed_with_issues`, not as approved. With these fixes it fails safely and says what it could not test, but the depth of the analysis depends on the model. The benchmark exists to measure exactly that.

## Quickstart

Requirements: Python 3.11+ on Linux or macOS (on Windows, use WSL2 or Docker). A GPU is optional and only matters for running a local model.

```bash
pip install -e ".[dev]"
ads seed                                   # synthetic warehouse -> data/warehouse.duckdb

# Offline demo, no API key (replays a recorded session)
ADS_LLM_PROVIDER=replay ads ask "Analyze our sales data, identify the main reasons for the decline in revenue in the second half of 2025, and recommend actions."

# Live
export OPENAI_API_KEY=sk-...
ads ask "Which customer segment is most sensitive to price changes?"
ads baseline "Which customer segment is most sensitive to price changes?"
ads reproduce runs/<id>
ads benchmark
```

**Notebook:** [`notebooks/quickstart.ipynb`](notebooks/quickstart.ipynb) walks through installation, the offline demo, a live run with a local or hosted model, reproduction and the benchmark. It runs in any Jupyter environment: a laptop, a GPU server or a hosted notebook service. It detects what is available (an existing Ollama server, environment variables or a notebook secret store for API keys) instead of assuming one platform.

**API and Docker**

```bash
docker compose up --build                  # API + PostgreSQL, seeds on first start
curl -X POST localhost:8000/runs -H 'content-type: application/json' \
     -d '{"question": "Why did revenue fall in H2 2025?"}'
curl localhost:8000/runs/<id>              # status, pending approval, answer, usage
curl -X POST localhost:8000/runs/<id>/approval -H 'content-type: application/json' -d '{"approved": true}'
open http://localhost:8000/runs/<id>/report
```

Interactive docs are at `/docs` and the workflow diagram at `GET /graph`.

### Model providers

| Provider | Setup | Notes |
|---|---|---|
| `openai`, `anthropic` | `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` | Any OpenAI-compatible gateway also works via `ADS_BASE_URL` |
| `gemini` | `GEMINI_API_KEY`, `ADS_MODEL=<flash model>` | Free tier via Google AI Studio |
| `groq` | `GROQ_API_KEY` | Free tier with tight token limits |
| `openrouter` | `OPENROUTER_API_KEY` | Free models, about 50 requests per day |
| `ollama` | `ollama pull qwen2.5:14b` | Local, no limits; uses constrained decoding and output caps |

A full analysis makes about 20 LLM calls. Use `ADS_RPM` to stay under free-tier rate limits.

**Warehouses:** DuckDB (default, no setup) or PostgreSQL (`ADS_WAREHOUSE=postgres`, `DATABASE_URL`). The same data produces the same fingerprint on both.

## Troubleshooting

| Symptom | What to do |
|---|---|
| A step takes far longer than the others | Check `runs/<id>/trace.jsonl` and `ollama ps`. The model should show `100% GPU`. |
| `could not obtain a valid ...` | The model failed the output schema after all retries. The task is marked failed and the run continues. A larger model reduces this. |
| Rate-limit errors on free tiers | Lower `ADS_RPM`. |
| Prompts look truncated on a local model | Set `ADS_MAX_PROMPT_TOKENS` below the model's context window (the Ollama default is 11,000 for a 16k context). |

## Tests

```bash
pytest                                                  # 76 tests, about 1 minute, no API key
DATABASE_URL=postgresql://... pytest -m postgres        # the same workflow on PostgreSQL
```

The tests cover guard and sandbox escape attempts, PII detection, recovery of the planted causes and the critic's number tracing. They also run the full graph (auto-approve, human approve, human deny), reproduce runs without an LLM, and exercise the API approval flow, the baseline and the benchmark grading. Every failure mode from the local-model runs has a regression test, including a server that hangs and a model that loops.

## Project layout

```
src/ads/
  agents/        planner, analyst, specialists (sql/python/viz), critic, reporter, schemas
  graph/         state and reducers, LangGraph wiring, engine (start / interrupt / resume)
  tools/         sql_guard, sandbox, charts
  llm/           provider-agnostic client, record/replay, pricing
  data/          warehouse (DuckDB/Postgres, profiler), synthetic data with planted causes
  report/        Markdown/HTML rendering and the run manifest
  baseline/      single-agent tool-calling loop
  api/           FastAPI service
  benchmark.py, reproduce.py, tracing.py, cli.py
benchmarks/tasks.json      questions and gold SQL
cassettes/                 replay fixtures
docs/                      sample run, live run, benchmark results
notebooks/                 quickstart notebook (any Jupyter environment)
```

## Limitations

- The offline demo uses a hand-written replay fixture. Its SQL and Python were executed against the seeded data and the narrative quotes the real outputs, but it demonstrates the workflow rather than model quality. Live runs and the benchmark measure model quality.
- Tasks run sequentially. Independent SQL tasks could fan out in parallel with LangGraph `Send`.
- The sandbox is process-level. Untrusted multi-tenant use would need gVisor or Firecracker behind the same interface.
- The default checkpointer is in memory. `langgraph-checkpoint-postgres` would let paused runs survive restarts.
- Prices in `llm/pricing.py` are illustrative; set `ADS_PRICE_*` to match a real contract.
