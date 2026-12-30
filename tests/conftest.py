from __future__ import annotations

from pathlib import Path

import pytest

from ads.config import Settings
from ads.data.synth import generate, write_outputs
from ads.data.warehouse import DuckDBWarehouse

ROOT = Path(__file__).resolve().parents[1]
CASSETTE = str(ROOT / "cassettes" / "sales_decline.json")
QUESTION = ("Analyze our sales data, identify the main reasons for the decline in revenue "
            "in the second half of 2025, and recommend actions.")


@pytest.fixture(scope="session")
def synth():
    return generate(seed=7)


@pytest.fixture(scope="session")
def data_dir(tmp_path_factory, synth):
    d = tmp_path_factory.mktemp("data")
    write_outputs(synth, d)
    DuckDBWarehouse(str(d / "warehouse.duckdb")).load(synth.tables)
    return d


@pytest.fixture(scope="session")
def warehouse(data_dir):
    return DuckDBWarehouse(str(data_dir / "warehouse.duckdb"), str(data_dir / "catalog.json"))


@pytest.fixture
def settings(data_dir, tmp_path):
    return Settings(duckdb_path=str(data_dir / "warehouse.duckdb"), catalog_path=str(data_dir / "catalog.json"),
                    llm_provider="replay", cassette=CASSETTE, runs_dir=str(tmp_path / "runs"))
