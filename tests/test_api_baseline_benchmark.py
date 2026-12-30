"""FastAPI flow, single-agent baseline, benchmark grading and harness."""

import json
import time

import pytest
from conftest import QUESTION
from fastapi.testclient import TestClient

from ads.api.app import create_app
from ads.baseline.single_agent import run_single_agent
from ads.benchmark import grade, run_benchmark
from ads.graph.engine import Engine
from ads.llm.base import CostTracker
from ads.llm.providers import ReplayLLM


def _wait(client, rid, until, timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        body = client.get(f"/runs/{rid}").json()
        if body["status"] in until:
            return body
        time.sleep(0.2)
    raise AssertionError(f"timeout, last status {body['status']}")


def test_api_run_with_approval(settings, warehouse):
    client = TestClient(create_app(Engine(settings, warehouse=warehouse)))
    rid = client.post("/runs", json={"question": QUESTION}).json()["run_id"]
    body = _wait(client, rid, {"awaiting_approval", "failed"})
    assert body["status"] == "awaiting_approval" and body["pending_approval"]["task_id"] == "t7"
    assert client.post(f"/runs/{rid}/approval", json={"approved": True, "reviewer": "test"}).status_code == 202
    body = _wait(client, rid, {"completed", "failed"})
    assert body["status"] == "completed"
    assert "<html" in client.get(f"/runs/{rid}/report").text
    assert client.get(f"/runs/{rid}/manifest").json()["critic"]["rounds"] == 2
    assert any(s["name"] == "critic" for s in client.get(f"/runs/{rid}/trace").json())
    assert client.post(f"/runs/{rid}/approval", json={"approved": True}).status_code == 409


def _single_agent_cassette(tmp_path):
    calls = [
        {"content": "", "tool_calls": [{"id": "c1", "name": "run_sql", "args": {"sql": "SELECT rg.region_nme FROM regions rg"}}]},
        {"content": "", "tool_calls": [{"id": "c2", "name": "run_sql", "args": {"sql":
            "SELECT rg.region_name, SUM(CASE WHEN o.order_date >= DATE '2025-07-01' THEN i.quantity*i.unit_price ELSE 0 END) - "
            "SUM(CASE WHEN o.order_date < DATE '2025-07-01' THEN i.quantity*i.unit_price ELSE 0 END) AS delta "
            "FROM order_items i JOIN orders o ON o.order_id=i.order_id JOIN customers c ON c.customer_id=o.customer_id "
            "JOIN regions rg ON rg.region_id=c.region_id WHERE o.order_date >= DATE '2025-01-01' GROUP BY 1 ORDER BY 2"}}]},
        {"content": "", "tool_calls": [{"id": "c3", "name": "final_answer", "args": {
            "answer": "EMEA had the largest decrease.", "answer_label": "EMEA", "answer_value": None,
            "report_markdown": "EMEA fell most."}}]},
    ]
    p = tmp_path / "single.json"
    p.write_text(json.dumps({"meta": {"model": "gpt-4.1-mini"}, "calls": {"single_agent": calls}}))
    return str(p)


def test_single_agent_baseline(settings, warehouse, tmp_path):
    llm = ReplayLLM(_single_agent_cassette(tmp_path), CostTracker())
    r = run_single_agent("Which region declined most?", settings, llm=llm, warehouse=warehouse)
    assert r.status == "completed" and r.answer["label"] == "EMEA"
    assert r.stats == {"sql_queries": 2, "sql_errors": 1, "python_runs": 0, "python_errors": 0, "steps": 3, "no_tool_turns": 0}


@pytest.mark.parametrize("task,gold,answer,ok", [
    ({"kind": "label"}, "EMEA Enterprise", {"label": "EMEA - Enterprise"}, True),
    ({"kind": "label"}, "EMEA", {"label": "APAC"}, False),
    ({"kind": "number", "abs_tol": 0.2}, -5.72, {"value": 5.7}, True),  # sign-insensitive
    ({"kind": "number", "abs_tol": 0.2}, -5.72, {"value": -0.057}, True),  # fraction vs percent
    ({"kind": "number", "rel_tol": 0.0}, 45, {"value": 44}, False),
    ({"kind": "number", "rel_tol": 0.005}, 13709979.49, {"value": None, "text": "about 13.71M"}, True),
])
def test_grading(task, gold, answer, ok):
    assert grade(task, gold, answer)[0] is ok


def test_benchmark_harness(settings, tmp_path):
    tasks = json.loads(open("benchmarks/tasks.json").read())
    one = {"tasks": [t for t in tasks["tasks"] if t["id"] == "q03_region_decline"]}
    tp = tmp_path / "tasks.json"
    tp.write_text(json.dumps(one))
    cas = _single_agent_cassette(tmp_path)
    out = run_benchmark(settings, str(tp), ["single_agent"], out_dir=str(tmp_path / "res"),
                        factories={"single_agent": lambda: ReplayLLM(cas, CostTracker())})
    assert out["summary"]["single_agent"]["accuracy"] == 1.0
    assert out["summary"]["single_agent"]["sql_execution_success"] == 0.5
    assert (tmp_path / "res" / "latest.md").exists()


@pytest.mark.parametrize("provider,env,model", [
    ("groq", {"GROQ_API_KEY": "x"}, "openai/gpt-oss-120b"),
    ("openrouter", {"OPENROUTER_API_KEY": "x"}, "openrouter/free"),
    ("ollama", {}, "qwen2.5:14b"),
    ("gemini", {"GEMINI_API_KEY": "x", "ADS_MODEL": "my-gemini-model"}, "my-gemini-model"),
])
def test_free_provider_presets(monkeypatch, settings, provider, env, model):
    from ads.llm.providers import build_llm

    monkeypatch.delenv("ADS_MODEL", raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    s = settings.with_(llm_provider=provider, model=env.get("ADS_MODEL", "gpt-4.1-mini"), requests_per_minute=10)
    llm = build_llm(s)
    assert llm.model_name == model and llm.chat.rate_limiter is not None


def test_free_provider_requires_key(monkeypatch, settings):
    from ads.llm.providers import build_llm

    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    with pytest.raises(ValueError, match="GROQ_API_KEY"):
        build_llm(settings.with_(llm_provider="groq"))


def test_ollama_local_defaults(monkeypatch, settings):
    from ads.llm.providers import build_llm

    monkeypatch.setenv("ADS_MODEL", "qwen3:14b")
    llm = build_llm(settings.with_(llm_provider="ollama", model="qwen3:14b"))
    assert llm.chat.max_retries == 0 and llm.chat.request_timeout == 600
    assert llm.chat.extra_body == {"max_tokens": 3000}
    assert llm.system_suffix == " /no_think"
