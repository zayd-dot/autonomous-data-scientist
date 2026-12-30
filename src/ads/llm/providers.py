"""Concrete LLM clients: LangChain-backed (OpenAI / Anthropic / any OpenAI-compatible
gateway), plus record & replay for deterministic, zero-cost CI runs."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from pydantic import BaseModel, ValidationError

from ads.config import Settings
from ads.llm.base import AssistantTurn, CostTracker, LLMClient, LLMError, T, ToolCall


def _to_lc_messages(messages: list[dict]):
    from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

    out = []
    for m in messages:
        r = m["role"]
        if r == "system":
            out.append(SystemMessage(m["content"]))
        elif r == "user":
            out.append(HumanMessage(m["content"]))
        elif r == "assistant":
            out.append(AIMessage(content=m.get("content", ""), tool_calls=[
                {"id": t["id"], "name": t["name"], "args": t["args"]} for t in m.get("tool_calls", [])
            ]))
        elif r == "tool":
            out.append(ToolMessage(content=m["content"], tool_call_id=m["tool_call_id"]))
    return out


class LangChainLLM(LLMClient):
    """Wraps any LangChain chat model that supports tool calling."""

    def __init__(self, chat_model, model_name: str, tracker: CostTracker | None = None,
                 max_parse_retries: int = 2, system_suffix: str = "", method: str = "function_calling"):
        super().__init__(tracker)
        self.chat = chat_model
        self.model_name = model_name
        self.max_parse_retries = max_parse_retries
        # e.g. "/no_think" turns off Qwen3's long reasoning traces, which are slow on small GPUs
        self.system_suffix = system_suffix
        # json_schema = server-side constrained decoding (Ollama, OpenAI): the model cannot
        # emit anything but schema-valid JSON. Falls back to tool calling if unsupported.
        self.method = method

    def structured(self, role: str, system: str, user: str, schema: type[T]) -> T:
        from langchain_core.messages import HumanMessage, SystemMessage

        msgs = [SystemMessage(system + self.system_suffix), HumanMessage(user)]
        last_err = None
        for attempt in range(self.max_parse_retries + 1):
            t0 = time.perf_counter()
            # a retry at temperature 0 repeats the same failure verbatim; sample a different answer
            chat = self._chat_for(role, warm=attempt > 0)
            # alternate decoding strategies across attempts: if constrained JSON loops on this
            # prompt, unconstrained tool calling is an independent second chance (and vice versa)
            method = self.method if attempt % 2 == 0 else (
                "function_calling" if self.method == "json_schema" else self.method)
            try:
                out = self._invoke_structured(chat, schema, msgs, role, attempt, method)
            except Exception as e:  # noqa: BLE001
                if _is_length(e):
                    self._record(role, 0, self.role_max_tokens(role), t0)
                    last_err = "the answer hit the length limit (it was too long or repetitive)"
                    msgs = msgs + [HumanMessage(f"Your previous answer was cut off: {last_err}. "
                                                f"Return a short, valid {schema.__name__} object with no repetition.")]
                    continue
                if not _is_transient(e):
                    raise
                self._record(role, 0, 0, t0)
                last_err = f"{type(e).__name__}: {e}"[:300]
                continue
            um = getattr(out["raw"], "usage_metadata", None) or {}
            self._record(role, um.get("input_tokens", 0), um.get("output_tokens", 0), t0)
            if out.get("parsed") is not None:
                return out["parsed"]
            last_err = out.get("parsing_error") or "the reply contained no structured output (plain text instead)"
            # structured-output repair: show the model its own validation error
            msgs = msgs + [HumanMessage(
                f"Your previous output failed schema validation: {str(last_err)[:500]}. "
                f"Return a valid {schema.__name__} object, concisely.")]
        raise LLMError(f"{role}: could not obtain a valid {schema.__name__}: {last_err}")

    # output budgets per agent for local models: a runaway costs ~1 min instead of ~4
    ROLE_MAX_TOKENS = {"sql_agent": 1000, "viz_agent": 600, "python_agent": 1500, "critic": 2000}

    def role_max_tokens(self, role: str) -> int:
        cap = (getattr(self.chat, "extra_body", None) or {}).get("max_tokens")
        return min(cap, self.ROLE_MAX_TOKENS.get(role, cap)) if cap else 0

    def _chat_for(self, role: str, warm: bool):
        upd = {}
        if warm:  # a retry at temperature 0 repeats the same failure verbatim; sample a different answer
            upd["temperature"] = 0.4
        if self.role_max_tokens(role):
            upd["extra_body"] = {**self.chat.extra_body, "max_tokens": self.role_max_tokens(role)}
        if not upd:
            return self.chat
        try:
            return self.chat.model_copy(update=upd)
        except Exception:  # noqa: BLE001 - non-pydantic chat models
            return self.chat

    def _invoke_structured(self, chat, schema, msgs, role, attempt, method=None):
        method = method or self.method
        cfg = {"run_name": role, "tags": [role], "metadata": {"agent": role, "attempt": attempt, "method": method}}
        try:
            return chat.with_structured_output(schema, include_raw=True, method=method).invoke(msgs, config=cfg)
        except Exception as e:  # server rejected response_format -> use tool calling from now on
            if method != "function_calling" and "BadRequest" in type(e).__name__:
                self.method = "function_calling"
                return chat.with_structured_output(schema, include_raw=True, method="function_calling").invoke(msgs, config=cfg)
            raise

    def tool_step(self, role: str, messages: list[dict], tools: list[dict]) -> AssistantTurn:
        t0 = time.perf_counter()
        if self.system_suffix and messages and messages[0]["role"] == "system":
            messages = [{**messages[0], "content": messages[0]["content"] + self.system_suffix}, *messages[1:]]
        try:
            ai = self.chat.bind_tools(tools).invoke(
                _to_lc_messages(messages), config={"run_name": role, "tags": [role]})
        except Exception as e:  # noqa: BLE001
            if _is_transient(e):
                self._record(role, 0, 0, t0)
                raise LLMError(f"{role}: {type(e).__name__}: {e}"[:300]) from e
            raise
        um = getattr(ai, "usage_metadata", None) or {}
        self._record(role, um.get("input_tokens", 0), um.get("output_tokens", 0), t0)
        content = ai.content if isinstance(ai.content, str) else " ".join(
            b.get("text", "") for b in ai.content if isinstance(b, dict))
        return AssistantTurn(content, [ToolCall(t["id"] or f"call_{i}", t["name"], t["args"])
                                       for i, t in enumerate(ai.tool_calls)])


def _is_length(e: Exception) -> bool:
    """The answer was cut off at the output cap (OpenAI SDK raises on parse)."""
    msg = str(e)
    return ("LengthFinishReason" in type(e).__name__ or "length limit" in msg
            or "repeat limit" in msg)  # Ollama aborts looping generations with this 500 error


def _is_transient(e: Exception) -> bool:
    """Timeouts / dropped connections: treat as a failed attempt, not a crash."""
    n = type(e).__name__
    return any(k in n for k in ("Timeout", "APIConnectionError", "RemoteProtocolError", "ReadError"))


class ReplayLLM(LLMClient):
    """Plays back recorded responses, keyed by agent role and call order.

    Makes the full multi-agent graph testable offline and bit-for-bit reproducible.
    Token counts are estimated (chars / 4) and flagged as such in reports.
    """

    def __init__(self, cassette_path: str, tracker: CostTracker | None = None):
        super().__init__(tracker)
        data = json.loads(Path(cassette_path).read_text())
        self.model_name = data.get("meta", {}).get("model", "replay")
        self.calls: dict[str, list] = data["calls"]
        self.cursor: dict[str, int] = {}
        self._lock = threading.Lock()

    def _next(self, role: str):
        with self._lock:
            i = self.cursor.get(role, 0)
            seq = self.calls.get(role, [])
            if i >= len(seq):
                raise LLMError(f"Cassette exhausted for role '{role}' (call #{i + 1}).")
            self.cursor[role] = i + 1
            return seq[i]

    def structured(self, role: str, system: str, user: str, schema: type[T]) -> T:
        t0 = time.perf_counter()
        resp = self._next(role)
        try:
            obj = schema.model_validate(resp)
        except ValidationError as e:
            raise LLMError(f"Cassette entry for {role} does not match {schema.__name__}: {e}") from e
        self._record(role, (len(system) + len(user)) // 4, len(json.dumps(resp)) // 4, t0, estimated=True)
        return obj

    def tool_step(self, role: str, messages: list[dict], tools: list[dict]) -> AssistantTurn:
        t0 = time.perf_counter()
        resp = self._next(role)
        prompt_chars = sum(len(str(m.get("content", ""))) for m in messages) + len(json.dumps(tools))
        self._record(role, prompt_chars // 4, len(json.dumps(resp)) // 4, t0, estimated=True)
        return AssistantTurn.from_dict(resp)


class RecordingLLM(LLMClient):
    """Proxies a real client and records each response into a cassette file."""

    def __init__(self, inner: LLMClient, path: str):
        super().__init__(inner.tracker)
        self.inner, self.path = inner, path
        self.model_name = inner.model_name
        self.calls: dict[str, list] = {}
        self._lock = threading.Lock()

    def _store(self, role: str, payload) -> None:
        with self._lock:
            self.calls.setdefault(role, []).append(payload)
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
            Path(self.path).write_text(json.dumps(
                {"meta": {"model": self.model_name, "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%S")},
                 "calls": self.calls}, indent=2, default=str))

    def structured(self, role: str, system: str, user: str, schema: type[T]) -> T:
        obj = self.inner.structured(role, system, user, schema)
        self._store(role, obj.model_dump(mode="json"))
        return obj

    def tool_step(self, role: str, messages: list[dict], tools: list[dict]) -> AssistantTurn:
        turn = self.inner.tool_step(role, messages, tools)
        self._store(role, turn.to_dict())
        return turn


# Free / low-cost OpenAI-compatible providers: (base_url, api-key env var, default model).
# Model names change often — override with ADS_MODEL using the provider's current model list.
PRESETS = {
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai/", "GEMINI_API_KEY", None),
    "groq": ("https://api.groq.com/openai/v1", "GROQ_API_KEY", "openai/gpt-oss-120b"),
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY", "openrouter/free"),
    "ollama": ("http://localhost:11434/v1", None, "qwen2.5:14b"),
}


def build_llm(settings: Settings, tracker: CostTracker | None = None,
              cassette: str | None = None) -> LLMClient:
    tracker = tracker or CostTracker()
    p = settings.llm_provider
    suffix = ""
    method = settings.structured_method or "function_calling"
    if p == "replay":
        return ReplayLLM(cassette or settings.cassette, tracker)
    if p == "anthropic":
        from langchain_anthropic import ChatAnthropic

        chat = ChatAnthropic(model=settings.model, temperature=settings.temperature,
                             max_retries=4, max_tokens=4096, timeout=settings.llm_timeout_s or 120)
    elif p in ("openai", "openai_compatible", *PRESETS):
        import os

        from langchain_openai import ChatOpenAI

        kw: dict = {}
        model = settings.model
        if p in PRESETS:
            url, key_env, default_model = PRESETS[p]
            kw["base_url"] = settings.base_url or url
            kw["api_key"] = os.environ.get(key_env, "") if key_env else "ollama"
            if key_env and not kw["api_key"]:
                raise ValueError(f"ADS_LLM_PROVIDER={p} needs {key_env} to be set")
            if not os.environ.get("ADS_MODEL"):
                if default_model is None:
                    raise ValueError(f"Set ADS_MODEL to a model from your {p} account's model list")
                model = default_model
        elif settings.base_url:
            kw["base_url"] = settings.base_url
        if settings.requests_per_minute > 0:
            from langchain_core.rate_limiters import InMemoryRateLimiter

            kw["rate_limiter"] = InMemoryRateLimiter(
                requests_per_second=settings.requests_per_minute / 60, check_every_n_seconds=0.1, max_bucket_size=1)
        local = p == "ollama"
        timeout = settings.llm_timeout_s or (600 if local else 180)
        # a local server is never rate-limited: SDK retries of a slow request only repeat the wait
        retries = 0 if local else (8 if p in PRESETS else 4)
        if local:
            kw["extra_body"] = {"max_tokens": settings.max_output_tokens}
        else:
            kw["max_tokens"] = settings.max_output_tokens
        chat = ChatOpenAI(model=model, temperature=settings.temperature,
                          max_retries=retries, timeout=timeout, **kw)
        settings = settings.with_(model=model)
        if local and model.lower().startswith("qwen3"):
            suffix = " /no_think"
        if local and not settings.structured_method:
            method = "json_schema"
    else:
        raise ValueError(f"Unknown ADS_LLM_PROVIDER={p!r}")
    llm: LLMClient = LangChainLLM(chat, settings.model, tracker, system_suffix=suffix, method=method)
    if settings.record_cassette:
        llm = RecordingLLM(llm, settings.record_cassette)
    return llm


__all__ = ["LangChainLLM", "ReplayLLM", "RecordingLLM", "build_llm", "BaseModel"]
