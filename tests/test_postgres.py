"""Same workflow on PostgreSQL. Runs only when DATABASE_URL points at a server."""

import os

import pytest
from conftest import QUESTION

pytestmark = pytest.mark.postgres
URL = os.environ.get("DATABASE_URL", "")


@pytest.mark.skipif(not URL, reason="DATABASE_URL not set")
def test_postgres_end_to_end(settings, synth, warehouse):
    from ads.data.warehouse import PostgresWarehouse
    from ads.graph.engine import Engine

    pg = PostgresWarehouse(URL, settings.catalog_path)
    pg.load(synth.tables)
    assert pg.fingerprint() == warehouse.fingerprint()  # identical data on both engines
    r = Engine(settings.with_(warehouse="postgres", database_url=URL, auto_approve=True), warehouse=pg).start(QUESTION)
    assert r.status == "completed", r.error
