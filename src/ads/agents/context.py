"""Helpers that turn run state into compact prompt context."""

from __future__ import annotations

import json

import pandas as pd


def df_preview(df: pd.DataFrame, max_rows: int = 15) -> str:
    if df is None:
        return "(no table)"
    d = df.head(max_rows).copy()
    for c in d.columns:
        if pd.api.types.is_float_dtype(d[c]):
            d[c] = d[c].round(4)
    txt = d.to_string(index=False, max_colwidth=40)
    more = f"\n... ({len(df):,} rows total)" if len(df) > max_rows else f"\n({len(df):,} rows)"
    return txt + more


def columns_desc(df: pd.DataFrame) -> str:
    return ", ".join(f"{c}:{str(t)}" for c, t in df.dtypes.items())


def _trim_preview(preview: str, rows: int) -> str:
    lines = preview.splitlines()
    if len(lines) <= rows + 2:
        return preview
    tail = lines[-1] if lines[-1].startswith(("...", "(")) else ""
    return "\n".join(lines[: rows + 1] + ([tail] if tail else []))


def artifact_digest(art: dict, full: bool = False, rows: int = 15, sql_chars: int = 600,
                    result_chars: int = 1500) -> str:
    lines = [f"[{art['task_id']}] {art['agent'].upper()} — {art['objective']}",
             f"  status: {art['status']}"]
    if art.get("error") and art["status"] != "ok":
        lines.append(f"  error: {art['error'][:300]}")
    if art.get("sql"):
        sql = art["sql"] if full else art["sql"][:sql_chars]
        lines.append("  sql: " + sql.replace("\n", "\n       "))
    if art.get("code") and full:
        lines.append("  code:\n" + "\n".join("    " + ln for ln in art["code"].splitlines()))
    if art.get("result") is not None:
        r = json.dumps(_strip_tables(art["result"]), default=str)
        lines.append(f"  result: {r[:result_chars]}")
    if art.get("preview"):
        lines.append("  output:\n" + "\n".join("    " + ln for ln in _trim_preview(art["preview"], rows).splitlines()))
    if art.get("chart_spec"):
        lines.append(f"  chart: {art['chart_spec'].get('chart_type')} '{art['chart_spec'].get('title')}'")
    return "\n".join(lines)


def _strip_tables(v):
    """Python results can embed tables; the preview already shows them."""
    if isinstance(v, dict):
        if v.get("__table__"):
            return {"table_columns": v["columns"], "n_rows": v["n_rows"], "rows": v["rows"][:15]}
        return {k: _strip_tables(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_strip_tables(x) for x in v[:50]]
    return v


def evidence_block(artifacts: dict[str, dict], ids: list[str] | None = None, full: bool = False,
                   max_chars: int = 0) -> str:
    """Evidence for prompts, progressively compressed to fit ``max_chars``.

    Small local models have small context windows; an over-long prompt is silently
    truncated from the start (dropping the instructions), so we shrink it ourselves.
    """
    ids = [i for i in (ids or list(artifacts)) if i in artifacts]
    levels = [(full, 15, 600, 1500), (full, 8, 400, 800), (False, 5, 250, 400), (False, 3, 150, 200)]
    txt = ""
    for f, rows, sql_c, res_c in levels:
        txt = "\n\n".join(artifact_digest(artifacts[i], f, rows, sql_c, res_c) for i in ids)
        if not max_chars or len(txt) <= max_chars:
            return txt
    return txt[:max_chars] + "\n...[evidence truncated to fit the model's context window]"


def messages_for(bus: list[dict], recipient: str, limit: int = 8) -> str:
    msgs = [m for m in bus if m["recipient"] in (recipient, "all")][-limit:]
    if not msgs:
        return ""
    return "Messages from other agents:\n" + "\n".join(
        f"- from {m['sender']} ({m['kind']}): {m['content']}" for m in msgs)
