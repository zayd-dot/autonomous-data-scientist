#!/bin/sh
# Seed the synthetic warehouse on first start (idempotent for DuckDB, re-seeds Postgres if empty).
set -e
if [ "${ADS_WAREHOUSE:-duckdb}" = "duckdb" ]; then
  [ -f "${ADS_DUCKDB_PATH:-data/warehouse.duckdb}" ] || ads seed
else
  python - <<'EOF' || ads seed
import os, psycopg
with psycopg.connect(os.environ["DATABASE_URL"]) as c:
    c.execute("SELECT 1 FROM orders LIMIT 1")
EOF
  # catalog/ground truth sidecar files are needed for column descriptions
  [ -f data/catalog.json ] || python -c "from ads.data.synth import generate, write_outputs; write_outputs(generate())"
fi
exec "$@"
