"""Warehouse abstraction over DuckDB (default, zero-setup) and PostgreSQL.

Every analytical query runs on a *read-only* connection with a timeout. The SQL
guard (tools/sql_guard.py) is the first line of defence; the read-only
connection is the second.
"""

from __future__ import annotations

import hashlib
import json
import threading
from abc import ABC, abstractmethod
from pathlib import Path

import pandas as pd

from ads.config import Settings


class QueryError(RuntimeError):
    pass


class Warehouse(ABC):
    dialect: str = "duckdb"

    def __init__(self, catalog_path: str | None = None):
        self.catalog: dict = {}
        if catalog_path and Path(catalog_path).exists():
            self.catalog = json.loads(Path(catalog_path).read_text())

    # -- core --------------------------------------------------------------------
    @abstractmethod
    def query(self, sql: str, timeout_s: int = 30) -> pd.DataFrame: ...

    @abstractmethod
    def schema(self) -> dict[str, list[tuple[str, str]]]:
        """{table: [(column, type), ...]} for user tables."""

    @abstractmethod
    def load(self, tables: dict[str, pd.DataFrame]) -> None:
        """(Re)create tables from DataFrames — used by `ads seed`."""

    # -- derived -----------------------------------------------------------------
    def fingerprint(self) -> str:
        """Cheap content hash (row counts + a numeric checksum per table).

        Stored in every report so a rerun can prove it used the same data.
        """
        parts = []
        for t, cols in sorted(self.schema().items()):
            num = [c for c, ty in cols if _is_numeric(ty)]
            agg = ", ".join([f'SUM(CAST("{c}" AS DOUBLE PRECISION)) AS s{i}' for i, c in enumerate(num[:4])]) or "0 AS s0"
            row = self.query(f'SELECT COUNT(*), {agg} FROM "{t}"').iloc[0].tolist()
            parts.append(f"{t}:{[round(float(x or 0), 2) for x in row]}")
        return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]

    def profile(self, sensitive_columns: tuple[str, ...] = ()) -> str:
        """Compact, LLM-friendly description of every table and column."""
        lines = [f"SQL dialect: {self.dialect}"]
        for t, cols in sorted(self.schema().items()):
            n = int(self.query(f'SELECT COUNT(*) AS n FROM "{t}"').iloc[0, 0])
            cat = self.catalog.get(t, {})
            lines.append(f"\nTABLE {t} ({n:,} rows) — {cat.get('_table', '')}".rstrip(" —"))
            for c, ty in cols:
                desc = cat.get(c, "")
                qual = f"{t}.{c}".lower()
                if qual in sensitive_columns:
                    lines.append(f"  - {c} {ty}: {desc} [SENSITIVE: requires human approval]")
                    continue
                stats = self._column_stats(t, c, ty)
                lines.append(f"  - {c} {ty}: {desc} {stats}".rstrip())
        return "\n".join(lines)

    def _column_stats(self, t: str, c: str, ty: str) -> str:
        q = f'SELECT COUNT(DISTINCT "{c}") AS d, SUM(CASE WHEN "{c}" IS NULL THEN 1 ELSE 0 END) AS nulls'
        if _is_numeric(ty) or _is_temporal(ty):
            q += f', MIN("{c}") AS lo, MAX("{c}") AS hi'
        r = self.query(q + f' FROM "{t}"').iloc[0]
        parts = [f"distinct={int(r['d'])}"]
        if int(r["nulls"] or 0):
            parts.append(f"nulls={int(r['nulls'])}")
        if "lo" in r:
            parts.append(f"range=[{_fmt(r['lo'])} .. {_fmt(r['hi'])}]")
        elif int(r["d"]) <= 12:
            vals = self.query(f'SELECT DISTINCT "{c}" AS v FROM "{t}" ORDER BY 1')["v"].tolist()
            parts.append(f"values={vals}")
        return "(" + ", ".join(parts) + ")"


def _is_numeric(ty: str) -> bool:
    ty = ty.upper()
    return any(k in ty for k in ("INT", "DOUBLE", "FLOAT", "DECIMAL", "NUMERIC", "REAL"))


def _is_temporal(ty: str) -> bool:
    ty = ty.upper()
    return "DATE" in ty or "TIME" in ty


def _fmt(v) -> str:
    if isinstance(v, float):
        return f"{v:,.2f}"
    return str(v)


# ---------------------------------------------------------------------------------------
class DuckDBWarehouse(Warehouse):
    dialect = "duckdb"

    def __init__(self, path: str, catalog_path: str | None = None):
        super().__init__(catalog_path)
        self.path = path

    def _connect(self, read_only: bool = True):
        import duckdb

        if read_only and not Path(self.path).exists():
            raise QueryError(f"DuckDB file {self.path} not found — run `ads seed` first.")
        return duckdb.connect(self.path, read_only=read_only)

    def query(self, sql: str, timeout_s: int = 30) -> pd.DataFrame:
        con = self._connect(read_only=True)
        timer = threading.Timer(timeout_s, con.interrupt)
        timer.start()
        try:
            return con.execute(sql).df()
        except Exception as e:  # duckdb raises many specific types
            msg = str(e)
            if "INTERRUPT" in msg.upper():
                msg = f"Query exceeded the {timeout_s}s timeout and was cancelled."
            raise QueryError(msg) from e
        finally:
            timer.cancel()
            con.close()

    def schema(self) -> dict[str, list[tuple[str, str]]]:
        con = self._connect()
        try:
            rows = con.execute(
                "SELECT table_name, column_name, data_type FROM information_schema.columns "
                "WHERE table_schema = 'main' AND table_name NOT LIKE '\\_%' ESCAPE '\\' "
                "ORDER BY table_name, ordinal_position"
            ).fetchall()
        finally:
            con.close()
        out: dict[str, list[tuple[str, str]]] = {}
        for t, c, ty in rows:
            out.setdefault(t, []).append((c, ty))
        return out

    def load(self, tables: dict[str, pd.DataFrame]) -> None:
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        con = self._connect(read_only=False)
        try:
            for name, df in tables.items():
                con.register("_tmp_df", df)
                con.execute(f'CREATE OR REPLACE TABLE "{name}" AS SELECT * FROM _tmp_df')
                con.unregister("_tmp_df")
        finally:
            con.close()


# ---------------------------------------------------------------------------------------
class PostgresWarehouse(Warehouse):
    dialect = "postgres"

    def __init__(self, url: str, catalog_path: str | None = None):
        super().__init__(catalog_path)
        self.url = url

    def _connect(self):
        import psycopg

        return psycopg.connect(self.url, autocommit=False)

    def query(self, sql: str, timeout_s: int = 30) -> pd.DataFrame:
        import psycopg

        try:
            with self._connect() as con, con.cursor() as cur:
                cur.execute("SET TRANSACTION READ ONLY")
                cur.execute(f"SET LOCAL statement_timeout = {int(timeout_s * 1000)}")
                cur.execute(sql)
                cols = [d.name for d in cur.description] if cur.description else []
                rows = cur.fetchall() if cur.description else []
                con.rollback()
        except psycopg.Error as e:
            raise QueryError(str(e).strip()) from e
        df = pd.DataFrame(rows, columns=cols)
        # psycopg returns Decimal for NUMERIC; analysts want floats
        for j in range(df.shape[1]):
            col = df.iloc[:, j]
            if col.dtype == object and len(df) and type(col.dropna().iloc[0] if col.notna().any() else None).__name__ == "Decimal":
                df.isetitem(j, col.astype(float))
        return df

    def schema(self) -> dict[str, list[tuple[str, str]]]:
        df = self.query(
            "SELECT table_name, column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = 'public' ORDER BY table_name, ordinal_position"
        )
        out: dict[str, list[tuple[str, str]]] = {}
        for r in df.itertuples(index=False):
            out.setdefault(r.table_name, []).append((r.column_name, r.data_type))
        return out

    def load(self, tables: dict[str, pd.DataFrame]) -> None:
        pg_type = {"int64": "BIGINT", "float64": "DOUBLE PRECISION", "object": "TEXT",
                   "bool": "BOOLEAN"}
        with self._connect() as con, con.cursor() as cur:
            for name, df in tables.items():
                cols = []
                for c in df.columns:
                    s = df[c]
                    if s.dtype == object and len(s) and hasattr(s.iloc[0], "isoformat"):
                        ty = "DATE"
                    else:
                        ty = pg_type.get(str(s.dtype), "TEXT")
                    cols.append(f'"{c}" {ty}')
                cur.execute(f'DROP TABLE IF EXISTS "{name}" CASCADE')
                cur.execute(f'CREATE TABLE "{name}" ({", ".join(cols)})')
                collist = ", ".join(f'"{c}"' for c in df.columns)
                with cur.copy(f'COPY "{name}" ({collist}) FROM STDIN') as cp:
                    for row in df.itertuples(index=False):
                        cp.write_row(row)
            con.commit()


def get_warehouse(settings: Settings) -> Warehouse:
    if settings.warehouse == "postgres":
        if not settings.database_url:
            raise ValueError("ADS_WAREHOUSE=postgres requires DATABASE_URL")
        return PostgresWarehouse(settings.database_url, settings.catalog_path)
    return DuckDBWarehouse(settings.duckdb_path, settings.catalog_path)
