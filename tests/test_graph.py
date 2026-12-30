"""End-to-end multi-agent runs on the replay cassette (deterministic, no API key)."""

import json
from pathlib import Path

from conftest import QUESTION

from ads.graph.engine import Engine
from ads.reproduce import reproduce


def test_full_run_auto_approve(settings, warehouse):
    eng = Engine(settings.with_(auto_approve=True), warehouse=warehouse)
    r = eng.start(QUESTION)
    assert r.status == "completed", r.error
    st = eng.state(r.run_id)

    # self-repair: t4's first query referenced a missing column, second attempt succeeded
    assert st["tasks"]["t4"]["attempts"] == 2 and "list_price" in st["tasks"]["t4"]["history"][0]["error"]
    # critic loop: v1 rejected (automated number check fired), follow-up task added, v2 approved
    assert len(st["synthesis_history"]) == 2
    assert "t13" in st["tasks"] and st["tasks"]["t13"]["origin"] == "critic"
    assert st["critique"]["approved"]
    assert any(m["kind"] == "handoff" for m in st["bus"])
    # PII artifact is not leaked into prompts / report previews
    assert st["artifacts"]["t7"]["contains_pii"] and "@" not in st["artifacts"]["t7"]["preview"]

    run_dir = Path(r.run_dir)
    for f in ("report.html", "report.md", "manifest.json", "trace.jsonl", "charts/t10.png"):
        assert (run_dir / f).exists(), f
    m = json.loads((run_dir / "manifest.json").read_text())
    assert m["usage"]["llm_calls"] == 21 and m["usage"]["cost_usd"] > 0
    assert m["approvals"][0]["by"] == "auto-approve policy"
    assert "45 of 101" in (run_dir / "report.md").read_text()


def test_human_approval_interrupt_and_resume(settings, warehouse):
    eng = Engine(settings, warehouse=warehouse)
    r = eng.start(QUESTION)
    assert r.status == "awaiting_approval"
    assert r.pending_approval["task_id"] == "t7"
    assert "customers.email" in r.pending_approval["sensitive_columns"]
    r2 = eng.resume(r.run_id, approved=True, comment="ok for outreach", by="operator")
    assert r2.status == "completed"
    st = eng.state(r.run_id)
    assert st["approvals"][0]["by"] == "operator" and st["artifacts"]["t7"]["status"] == "ok"


def test_human_denial_is_handled(settings, warehouse):
    eng = Engine(settings, warehouse=warehouse)
    r = eng.start(QUESTION)
    r2 = eng.resume(r.run_id, approved=False, comment="no PII please")
    assert r2.status == "completed"
    st = eng.state(r.run_id)
    assert st["artifacts"]["t7"]["status"] == "failed" and "Denied" in st["artifacts"]["t7"]["error"]


def test_reproduce_without_llm(settings, warehouse):
    r = Engine(settings.with_(auto_approve=True), warehouse=warehouse).start(QUESTION)
    out = reproduce(r.run_dir, warehouse)
    assert out["same_data"] and out["checked"] == 10 and out["identical"] == 10
