"""Runtime configuration, read from environment variables (see .env.example)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from pathlib import Path


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


def _env_int(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


def _env_float(name: str, default: float) -> float:
    return float(os.environ.get(name, default))


@dataclass(frozen=True)
class Settings:
    # --- warehouse -------------------------------------------------------
    warehouse: str = "duckdb"  # duckdb | postgres
    duckdb_path: str = "data/warehouse.duckdb"
    database_url: str = ""
    catalog_path: str = "data/catalog.json"

    # --- LLM ---------------------------------------------------------------
    llm_provider: str = "openai"  # openai | anthropic | gemini | groq | openrouter | ollama | replay
    model: str = "gpt-4.1-mini"
    base_url: str = ""  # any OpenAI-compatible gateway: Ollama, vLLM, Portkey, OpenRouter...
    temperature: float = 0.0
    max_prompt_tokens: int = 0  # 0 = unlimited; set below the model's context window (Ollama: 11000 for 16k)
    structured_method: str = ""  # "" = provider default; json_schema | function_calling
    llm_timeout_s: float = 0.0  # 0 = provider default (180 s cloud, 600 s local Ollama)
    max_output_tokens: int = 3000  # caps runaway generations (e.g. endless whitespace in constrained JSON)
    requests_per_minute: float = 0.0  # client-side throttle for free tiers; 0 = unlimited
    cassette: str = "cassettes/sales_decline.json"
    record_cassette: str = ""  # if set, real LLM responses are recorded here

    # --- execution limits --------------------------------------------------
    runs_dir: str = "runs"
    max_sql_rows: int = 5000
    sql_timeout_s: int = 30
    python_timeout_s: int = 30
    python_memory_mb: int = 1024
    max_repairs: int = 3  # self-correction attempts per task
    max_revisions: int = 2  # critic -> re-plan loops
    max_tasks: int = 12

    # --- governance ----------------------------------------------------------
    sensitive_columns: tuple[str, ...] = field(
        default_factory=lambda: ("customers.contact_name", "customers.email")
    )
    auto_approve: bool = False

    @classmethod
    def from_env(cls) -> "Settings":
        sens = _env("ADS_SENSITIVE_COLUMNS", "customers.contact_name,customers.email")
        return cls(
            warehouse=_env("ADS_WAREHOUSE", cls.warehouse),
            duckdb_path=_env("ADS_DUCKDB_PATH", cls.duckdb_path),
            database_url=_env("DATABASE_URL", ""),
            catalog_path=_env("ADS_CATALOG_PATH", cls.catalog_path),
            llm_provider=_env("ADS_LLM_PROVIDER", cls.llm_provider),
            model=_env("ADS_MODEL", cls.model),
            base_url=_env("ADS_BASE_URL", ""),
            temperature=_env_float("ADS_TEMPERATURE", cls.temperature),
            requests_per_minute=_env_float("ADS_RPM", 0.0),
            llm_timeout_s=_env_float("ADS_LLM_TIMEOUT_S", 0.0),
            max_output_tokens=_env_int("ADS_MAX_OUTPUT_TOKENS", 3000),
            max_prompt_tokens=_env_int("ADS_MAX_PROMPT_TOKENS",
                                       11000 if _env("ADS_LLM_PROVIDER", "") == "ollama" else 0),
            structured_method=_env("ADS_STRUCTURED_METHOD", ""),
            cassette=_env("ADS_CASSETTE", cls.cassette),
            record_cassette=_env("ADS_RECORD_CASSETTE", ""),
            runs_dir=_env("ADS_RUNS_DIR", cls.runs_dir),
            max_sql_rows=_env_int("ADS_MAX_SQL_ROWS", cls.max_sql_rows),
            sql_timeout_s=_env_int("ADS_SQL_TIMEOUT_S", cls.sql_timeout_s),
            python_timeout_s=_env_int("ADS_PY_TIMEOUT_S", cls.python_timeout_s),
            python_memory_mb=_env_int("ADS_PY_MEMORY_MB", cls.python_memory_mb),
            max_repairs=_env_int("ADS_MAX_REPAIRS", cls.max_repairs),
            max_revisions=_env_int("ADS_MAX_REVISIONS", cls.max_revisions),
            max_tasks=_env_int("ADS_MAX_TASKS", cls.max_tasks),
            sensitive_columns=tuple(s.strip().lower() for s in sens.split(",") if s.strip()),
            auto_approve=_env("ADS_AUTO_APPROVE", "false").lower() in {"1", "true", "yes"},
        )

    def with_(self, **kw) -> "Settings":
        return replace(self, **kw)

    @property
    def runs_path(self) -> Path:
        p = Path(self.runs_dir)
        p.mkdir(parents=True, exist_ok=True)
        return p
