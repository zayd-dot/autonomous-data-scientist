"""A local model that hangs (runaway generation) must cost one task, not the run."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer as HTTPServer

import pytest
from pydantic import BaseModel

from ads.llm.base import LLMError
from ads.llm.providers import LangChainLLM


class Ping(BaseModel):
    greeting: str
    number: int


@pytest.fixture
def flaky_server():
    seen = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(body)
            if self.server.hang_first and len(seen) == 1:
                time.sleep(3)  # longer than the client timeout
            args = json.dumps({"greeting": "hi", "number": 42})
            finish = "stop"
            if body.get("tools"):  # tool-calling request
                msg = {"role": "assistant", "content": None, "tool_calls": [
                    {"id": "c1", "type": "function", "function": {"name": "Ping", "arguments": args}}]}
            elif self.server.runaway_first and len(seen) == 1:  # constrained JSON that never ends
                msg, finish = {"role": "assistant", "content": '{"greeting": "' + " " * 50}, "length"
            else:
                msg = {"role": "assistant", "content": args}
            b = json.dumps({"id": "x", "object": "chat.completion", "created": 0, "model": "m",
                            "choices": [{"index": 0, "finish_reason": finish, "message": msg}],
                            "usage": {"prompt_tokens": 5, "completion_tokens": 5, "total_tokens": 10}}).encode()
            try:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    srv.hang_first = True
    srv.runaway_first = False
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv, seen
    srv.shutdown()


def _llm(port, timeout=1.0):
    from langchain_openai import ChatOpenAI

    chat = ChatOpenAI(model="m", base_url=f"http://127.0.0.1:{port}/v1", api_key="x", temperature=0,
                      max_retries=0, timeout=timeout, extra_body={"max_tokens": 3000})
    return LangChainLLM(chat, "m", method="json_schema")


def test_timeout_is_retried_with_a_different_sample(flaky_server):
    srv, seen = flaky_server
    out = _llm(srv.server_port).structured("sql_agent", "sys", "user", Ping)
    assert out.number == 42 and len(seen) == 2
    assert seen[0]["temperature"] == 0 and seen[1]["temperature"] == 0.4  # retry is not a verbatim repeat
    assert "response_format" in seen[0] and "tools" in seen[1]  # second attempt uses the other decoding method
    assert seen[0]["max_tokens"] == 1000  # per-agent output cap, sent under the field Ollama understands


def test_runaway_json_is_cut_off_and_recovered(flaky_server):
    """The exact failure from a live qwen2.5:14b run: constrained JSON hits the length cap."""
    srv, seen = flaky_server
    srv.hang_first, srv.runaway_first = False, True
    out = _llm(srv.server_port).structured("report_agent", "sys", "user", Ping)
    assert out.number == 42 and len(seen) == 2 and "tools" in seen[1]
    assert seen[0]["max_tokens"] == 3000


def test_persistent_timeout_becomes_llm_error(flaky_server):
    srv, seen = flaky_server
    llm = _llm(srv.server_port, timeout=0.2)
    srv.hang_first = False
    srv.RequestHandlerClass.do_POST_orig = srv.RequestHandlerClass.do_POST

    def always_hang(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        time.sleep(1)
    srv.RequestHandlerClass.do_POST = always_hang
    with pytest.raises(LLMError, match="Timeout"):
        llm.structured("sql_agent", "sys", "user", Ping)
