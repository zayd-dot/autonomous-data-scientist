"""Re-execute a finished run from its manifest — no LLM involved — and verify that
every SQL / Python output hashes to the same value as in the original run."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pandas as pd

from ads.data.warehouse import Warehouse
from ads.report.render import result_hash, table_hash
from ads.tools.charts import render_chart
from ads.tools.sandbox import run_python


def reproduce(run_dir: str | Path, warehouse: Warehouse, timeout_s: int = 30) -> dict:
    m = json.loads((Path(run_dir) / "manifest.json").read_text())
    fp_now = warehouse.fingerprint()
    tables: dict[str, pd.DataFrame] = {}
    rows = []
    for t in m["tasks"]:
        if t["status"] != "ok":
            rows.append({"id": t["id"], "agent": t["agent"], "result": "skipped (failed in original run)"})
            continue
        try:
            if t["agent"] == "sql":
                df = warehouse.query(t["sql"], timeout_s)
                tables[t["id"]] = df
                h = table_hash(df)
            elif t["agent"] == "python":
                r = run_python(t["code"], {i: tables[i] for i in t["inputs"] if i in tables}, timeout_s)
                if not r.ok:
                    raise RuntimeError(r.error)
                if r.table is not None:
                    tables[t["id"]] = r.table
                    h = table_hash(r.table)
                else:
                    h = result_hash(r.result)
            else:  # viz: re-render from the spec
                spec = t["chart_spec"]
                with tempfile.TemporaryDirectory() as d:
                    render_chart(spec, tables[spec["source"]], Path(d) / "c.png")
                rows.append({"id": t["id"], "agent": "viz", "result": "re-rendered"})
                continue
            same = h == t["output_hash"]
            rows.append({"id": t["id"], "agent": t["agent"], "result": "identical" if same else "DIFFERENT",
                         "hash": h, "original": t["output_hash"]})
        except Exception as e:  # noqa: BLE001
            rows.append({"id": t["id"], "agent": t["agent"], "result": f"error: {e}"})
    checked = [r for r in rows if r["agent"] in ("sql", "python") and "hash" in r]
    return {
        "run_id": m["run_id"],
        "data_fingerprint_original": m["warehouse"]["fingerprint"],
        "data_fingerprint_now": fp_now,
        "same_data": fp_now == m["warehouse"]["fingerprint"],
        "identical": sum(r["result"] == "identical" for r in checked),
        "checked": len(checked),
        "tasks": rows,
    }
