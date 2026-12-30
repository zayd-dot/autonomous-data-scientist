"""Render the final report (Markdown + self-contained HTML) and the run manifest.

The manifest records everything needed to reproduce the numbers without an LLM:
the exact SQL, Python and chart specs, a content hash of every output, the data
fingerprint, model, approvals, critic rounds, tokens and cost.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import re
import time
from pathlib import Path

import pandas as pd


def table_hash(df: pd.DataFrame) -> str:
    d = df.copy()
    for c in d.columns:
        if pd.api.types.is_float_dtype(d[c]):
            d[c] = d[c].round(6)
    return hashlib.sha256(d.to_csv(index=False).encode()).hexdigest()[:16]


def result_hash(obj) -> str:
    def norm(v):
        if isinstance(v, float):
            return round(v, 6)
        if isinstance(v, dict):
            return {k: norm(x) for k, x in sorted(v.items())}
        if isinstance(v, list):
            return [norm(x) for x in v]
        return v
    return hashlib.sha256(json.dumps(norm(obj), sort_keys=True, default=str).encode()).hexdigest()[:16]


def build_manifest(ctx, state: dict) -> dict:
    tasks = []
    for tid in state.get("task_order", []):
        t = state["tasks"][tid]
        a = state.get("artifacts", {}).get(tid, {})
        h = None
        if a.get("data_path") and Path(a["data_path"]).exists():
            h = table_hash(pd.read_parquet(a["data_path"]))
        elif a.get("result") is not None:
            h = result_hash(a["result"])
        tasks.append({
            "id": tid, "agent": t["agent"], "objective": t["objective"], "inputs": t.get("inputs", []),
            "origin": t.get("origin"), "status": a.get("status", t["status"]), "attempts": a.get("attempts", t.get("attempts")),
            "repairs": a.get("repairs", 0), "sql": a.get("sql"), "code": a.get("code"),
            "chart_spec": a.get("chart_spec"), "output_hash": h, "error": a.get("error"),
            "contains_pii": a.get("contains_pii", False),
        })
    syn = state.get("synthesis") or {}
    return {
        "run_id": ctx.run_id,
        "question": state.get("question"),
        "status": state.get("status"),
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "duration_s": round(time.perf_counter() - ctx.tracer.t0, 2),
        "llm": {"provider": ctx.settings.llm_provider, "model": ctx.llm.model_name,
                "temperature": ctx.settings.temperature},
        "warehouse": {"kind": ctx.settings.warehouse, "dialect": ctx.warehouse.dialect,
                      "fingerprint": ctx.warehouse.fingerprint()},
        "answer": {"text": syn.get("direct_answer"), "value": syn.get("answer_value"),
                   "label": syn.get("answer_label")},
        "tasks": tasks,
        "approvals": state.get("approvals", []),
        "critic": {"rounds": len(state.get("synthesis_history", [])), "final": state.get("critique"),
                   "automated_issues": state.get("auto_issues", []), "unresolved": state.get("unresolved", [])},
        "usage": ctx.tracker.totals(),
        "usage_by_role": ctx.tracker.by_role(),
        "bus": state.get("bus", []),
        "error": state.get("error"),
    }


# ----------------------------------------------------------------------------- markdown
def _cite_md(text: str) -> str:
    return re.sub(r"\[(t\d+[a-z]?)\]", r"[\1](#appendix-\1)", text)


def to_markdown(state: dict, manifest: dict) -> str:
    r = state["report"]
    arts = state["artifacts"]
    u = manifest["usage"]
    out = [f"# {r['title']}", "",
           f"> **Question:** {state['question']}", "",
           "## Executive summary", "", _cite_md(r["executive_summary"]), ""]
    for s in r["sections"]:
        out += [f"## {s['heading']}", "", _cite_md(s["body"]), ""]
        if s.get("chart") and arts.get(s["chart"], {}).get("chart_path"):
            out += [f"![{arts[s['chart']]['chart_spec']['title']}](charts/{s['chart']}.png)", ""]
    out += ["## Recommendations", "", "| Priority | Action | Rationale | Expected impact | Owner |",
            "|---|---|---|---|---|"]
    for rec in sorted(r["recommendations"], key=lambda x: x["priority"]):
        out.append(f"| {rec['priority']} | {rec['action']} | {_cite_md(rec['rationale'])} | "
                   f"{rec['expected_impact']} | {rec.get('owner', '')} |")
    if r.get("limitations"):
        out += ["", "## Limitations", ""] + [f"- {x}" for x in r["limitations"]]
    out += ["", "---", "## How this report was produced", "",
            f"- Run `{manifest['run_id']}` · model `{manifest['llm']['model']}` ({manifest['llm']['provider']})"
            f" · data fingerprint `{manifest['warehouse']['fingerprint']}`",
            f"- {len(manifest['tasks'])} tasks · {manifest['critic']['rounds']} critic round(s) · "
            f"{len(manifest['approvals'])} human approval(s)",
            f"- {u['llm_calls']} LLM calls · {u['total_tokens']:,} tokens"
            f"{' (estimated)' if u['estimated'] else ''} · ${u['cost_usd']:.4f} · {manifest['duration_s']}s",
            f"- Reproduce without an LLM: `ads reproduce {state['run_dir']}`", "",
            "## Appendix — evidence", ""]
    for t in manifest["tasks"]:
        a = arts.get(t["id"], {})
        out += [f'<a id="appendix-{t["id"]}"></a>', f"### [{t['id']}] {t['agent'].upper()} — {t['objective']}",
                f"Status: **{t['status']}** · attempts: {t['attempts']} · origin: {t['origin']}"
                f"{' · output hash `' + t['output_hash'] + '`' if t['output_hash'] else ''}", ""]
        if t["sql"]:
            out += ["```sql", t["sql"], "```"]
        if t["code"]:
            out += ["```python", t["code"], "```"]
        if a.get("preview") and t["agent"] != "viz":
            out += ["```text", a["preview"], "```"]
        if t.get("error"):
            out += [f"Error: `{t['error'][:300]}`"]
        out.append("")
    return "\n".join(out)


# ----------------------------------------------------------------------------- html
def _inline(text: str) -> str:
    t = html.escape(text)
    t = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t)
    t = re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
    t = re.sub(r"\[(t\d+[a-z]?)\]", r'<a class="cite" href="#appendix-\1">\1</a>', t)
    return t


def _blocks(text: str) -> str:
    out, items = [], []
    for line in text.splitlines() + [""]:
        s = line.strip()
        if s.startswith(("- ", "* ")):
            items.append(f"<li>{_inline(s[2:])}</li>")
            continue
        if items:
            out.append("<ul>" + "".join(items) + "</ul>")
            items = []
        if s:
            out.append(f"<p>{_inline(s)}</p>")
    return "\n".join(out)


def _img(path: str) -> str:
    b = base64.b64encode(Path(path).read_bytes()).decode()
    return f'<img alt="chart" src="data:image/png;base64,{b}">'


CSS = """
:root{--ink:#191919;--ink2:#666;--line:#e6e6e6;--accent:#257de0;--bg:#f9f9f9}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.6 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
main{max-width:920px;margin:0 auto;padding:48px 28px 80px;background:#fff;min-height:100vh}
h1{font-size:28px;line-height:1.25;margin:0 0 8px}h2{font-size:20px;margin:40px 0 10px;padding-top:8px;border-top:1px solid var(--line)}
h3{font-size:15px;margin:28px 0 6px}.q{color:var(--ink2);margin:0 0 28px}
.summary{background:#f3f7fd;border-left:3px solid var(--accent);padding:14px 18px;border-radius:4px}
img{width:100%;border:1px solid var(--line);border-radius:6px;margin:10px 0}
table{border-collapse:collapse;width:100%;font-size:14px}th,td{text-align:left;padding:8px 10px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--ink2);font-weight:600}.pill{display:inline-block;padding:1px 8px;border-radius:10px;font-size:12px;font-weight:600;background:#eef4fc;color:#1757ac}
.P1{background:#fdecec;color:#a52a2a}.P2{background:#fff4dc;color:#7a5600}
pre{background:#f6f6f6;border:1px solid var(--line);border-radius:6px;padding:10px 12px;overflow:auto;font-size:12.5px;line-height:1.45}
code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12.5px}a.cite{margin-left:3px;font-size:11px;font-weight:700;color:var(--accent);text-decoration:none;vertical-align:super}
.meta{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin:14px 0}.meta div{border:1px solid var(--line);border-radius:6px;padding:10px}
.meta b{display:block;font-size:18px}.meta span{color:var(--ink2);font-size:12px}details{margin:6px 0 14px}summary{cursor:pointer;color:var(--ink2)}
.ok{color:#006c10}.failed{color:#a52a2a}
"""


def to_html(state: dict, manifest: dict) -> str:
    r, arts, u = state["report"], state["artifacts"], manifest["usage"]
    h = [f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
         f"<title>{html.escape(r['title'])}</title><style>{CSS}</style></head><body><main>",
         f"<h1>{html.escape(r['title'])}</h1><p class='q'><strong>Question:</strong> {html.escape(state['question'])}</p>",
         f"<div class='summary'>{_blocks(r['executive_summary'])}</div>"]
    for s in r["sections"]:
        h.append(f"<h2>{html.escape(s['heading'])}</h2>{_blocks(s['body'])}")
        if s.get("chart") and arts.get(s["chart"], {}).get("chart_path"):
            h.append(_img(arts[s["chart"]]["chart_path"]))
    h.append("<h2>Recommendations</h2><table><tr><th>Priority</th><th>Action</th><th>Rationale</th><th>Expected impact</th><th>Owner</th></tr>")
    for rec in sorted(r["recommendations"], key=lambda x: x["priority"]):
        h.append(f"<tr><td><span class='pill {rec['priority']}'>{rec['priority']}</span></td><td>{_inline(rec['action'])}</td>"
                 f"<td>{_inline(rec['rationale'])}</td><td>{_inline(rec['expected_impact'])}</td><td>{_inline(rec.get('owner', ''))}</td></tr>")
    h.append("</table>")
    if r.get("limitations"):
        h.append("<h2>Limitations</h2><ul>" + "".join(f"<li>{_inline(x)}</li>" for x in r["limitations"]) + "</ul>")
    est = " (est.)" if u["estimated"] else ""
    h.append("<h2>How this report was produced</h2><div class='meta'>"
             f"<div><b>{len(manifest['tasks'])}</b><span>agent tasks</span></div>"
             f"<div><b>{manifest['critic']['rounds']}</b><span>critic rounds</span></div>"
             f"<div><b>{u['total_tokens']:,}</b><span>tokens{est}</span></div>"
             f"<div><b>${u['cost_usd']:.4f}</b><span>LLM cost{est}</span></div></div>"
             f"<p>Run <code>{manifest['run_id']}</code> · model <code>{html.escape(manifest['llm']['model'])}</code> · "
             f"data fingerprint <code>{manifest['warehouse']['fingerprint']}</code> · {manifest['duration_s']}s · "
             f"{len(manifest['approvals'])} human approval(s). Reproduce without an LLM: "
             f"<code>ads reproduce {html.escape(state['run_dir'])}</code></p>")
    h.append("<h2>Appendix — evidence</h2>")
    for t in manifest["tasks"]:
        a = arts.get(t["id"], {})
        h.append(f"<h3 id='appendix-{t['id']}'>[{t['id']}] {t['agent'].upper()} — {html.escape(t['objective'])}</h3>"
                 f"<p><span class='{ 'ok' if t['status'] == 'ok' else 'failed'}'>{t['status']}</span> · attempts {t['attempts']}"
                 f" · origin {t['origin']}{' · hash <code>' + t['output_hash'] + '</code>' if t['output_hash'] else ''}</p>")
        if t["sql"]:
            h.append(f"<details open><summary>SQL</summary><pre><code>{html.escape(t['sql'])}</code></pre></details>")
        if t["code"]:
            h.append(f"<details><summary>Python</summary><pre><code>{html.escape(t['code'])}</code></pre></details>")
        if a.get("preview") and t["agent"] != "viz":
            h.append(f"<details><summary>Output</summary><pre>{html.escape(a['preview'])}</pre></details>")
        if t.get("error"):
            h.append(f"<p class='failed'>Error: <code>{html.escape(t['error'][:300])}</code></p>")
    h.append("</main></body></html>")
    return "\n".join(h)


def render_report(ctx, state: dict) -> Path:
    manifest = build_manifest(ctx, state)
    d = ctx.run_dir
    (d / "manifest.json").write_text(json.dumps(manifest, indent=2, default=str))
    (d / "usage.json").write_text(json.dumps(ctx.tracker.to_list(), indent=2))
    (d / "report.md").write_text(to_markdown(state, manifest))
    (d / "report.html").write_text(to_html(state, manifest))
    return d / "report.html"


def write_failure_manifest(ctx, state: dict) -> None:
    manifest = build_manifest(ctx, state)
    (ctx.run_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, default=str))
