"""Static SQL policy enforcement using sqlglot's AST (not regexes).

Verdicts
--------
* ``allow``            – read-only query over known tables, safe to run.
* ``needs_approval``   – touches sensitive (PII) columns; a human must approve.
* ``reject``           – writes / DDL / file or network access / unknown tables /
                         multiple statements. Never executed; the agent gets the
                         reason back and must rewrite the query.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp

# Statement types that must never run. Resolved by name because sqlglot adds and
# renames expression classes between releases (e.g. Attach/Detach are recent).
_WRITE_NODE_NAMES = (
    "Insert", "Update", "Delete", "Drop", "Create", "Alter", "AlterTable", "Merge", "Copy",
    "Attach", "Detach", "Pragma", "Set", "Command", "TruncateTable", "Grant", "Revoke", "Use",
    "Transaction", "Commit", "Rollback", "Install", "LoadData", "Kill", "Analyze",
)
WRITE_NODES = tuple(getattr(exp, n) for n in _WRITE_NODE_NAMES if isinstance(getattr(exp, n, None), type))
# file system / network / catalog escape hatches in DuckDB & Postgres
BLOCKED_FUNCS = {
    "read_csv", "read_csv_auto", "read_parquet", "parquet_scan", "read_json", "read_json_auto",
    "read_ndjson", "read_text", "read_blob", "glob", "sniff_csv", "query", "query_table",
    "pg_read_file", "pg_read_binary_file", "pg_ls_dir", "lo_import", "lo_export", "dblink",
    "pg_sleep", "copy", "load_extension", "duckdb_secrets", "getenv", "current_setting",
}
SAFE_TABLE_FUNCS = {"generate_series", "range", "unnest"}


@dataclass
class GuardResult:
    verdict: str  # allow | needs_approval | reject
    sql: str  # possibly rewritten (LIMIT added, normalised)
    reasons: list[str] = field(default_factory=list)
    tables: list[str] = field(default_factory=list)
    sensitive_columns: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.verdict != "reject"


def check_sql(
    sql: str,
    known_tables: dict[str, list[str]],
    sensitive_columns: tuple[str, ...] = (),
    dialect: str = "duckdb",
    max_rows: int = 5000,
) -> GuardResult:
    sql = sql.strip()
    if sql.startswith("```"):  # models often wrap SQL in markdown fences
        sql = sql.split("\n", 1)[1] if "\n" in sql else ""
        sql = sql.rstrip().removesuffix("```")
    sql = sql.strip().rstrip(";").strip()
    if not sql:
        return GuardResult("reject", sql, ["Empty query."])
    try:
        stmts = [s for s in sqlglot.parse(sql, read=dialect) if s is not None]
    except sqlglot.errors.SqlglotError as e:  # ParseError, or TokenError for unterminated quotes
        return GuardResult("reject", sql, [f"SQL does not parse: {str(e).splitlines()[0]}"])
    if len(stmts) != 1:
        return GuardResult("reject", sql, ["Exactly one statement is allowed per query."])
    tree = stmts[0]

    if isinstance(tree, WRITE_NODES) or any(True for _ in tree.find_all(*WRITE_NODES)):
        return GuardResult("reject", sql, ["Only read-only SELECT queries are permitted."])
    if not isinstance(tree, (exp.Select, exp.Union, exp.Intersect, exp.Except, exp.Subquery)):
        return GuardResult("reject", sql, [f"Statement type {type(tree).__name__} is not allowed."])

    reasons: list[str] = []
    for f in tree.find_all(exp.Func):
        name = (f.sql_name() if not isinstance(f, exp.Anonymous) else f.name).lower()
        if name in BLOCKED_FUNCS:
            reasons.append(f"Function {name}() is blocked (file/network/system access).")

    known = {t.lower(): [c.lower() for c in cols] for t, cols in known_tables.items()}
    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    used: set[str] = set()
    for t in tree.find_all(exp.Table):
        name = t.name.lower()
        if not name:  # table-valued function
            fn = t.this
            fname = (fn.name if isinstance(fn, exp.Anonymous) else getattr(fn, "sql_name", lambda: "")()).lower()
            if fname not in SAFE_TABLE_FUNCS:
                reasons.append(f"Table function {fname or t.sql()} is not allowed.")
            continue
        if name in ctes:
            continue
        if t.db and t.db.lower() not in {"main", "public"}:
            reasons.append(f"Schema {t.db} is not accessible.")
        if name not in known:
            reasons.append(f"Unknown table '{t.name}'. Available: {sorted(known)}.")
        used.add(name)
    if reasons:
        return GuardResult("reject", sql, sorted(set(reasons)), tables=sorted(used))

    # --- sensitive column detection (conservative) -----------------------------------
    hits: set[str] = set()
    sens = [s.lower().split(".", 1) for s in sensitive_columns if "." in s]
    referenced = {c.name.lower() for c in tree.find_all(exp.Column) if not isinstance(c.this, exp.Star)}
    alias_to_table = {t.alias_or_name.lower(): t.name.lower() for t in tree.find_all(exp.Table) if t.name}
    star_tables: set[str] = set()  # tables whose columns are expanded by SELECT * / t.*
    for star in tree.find_all(exp.Star):
        parent = star.parent
        if isinstance(parent, exp.Column) and parent.table:  # t.*
            star_tables.add(alias_to_table.get(parent.table.lower(), parent.table.lower()))
        elif isinstance(parent, exp.Select):  # bare *
            star_tables |= used
        # COUNT(*) and friends expand nothing
    for table, col in sens:
        if table in used and (col in referenced or table in star_tables):
            hits.add(f"{table}.{col}")

    # --- enforce a row cap on the outermost query -------------------------------------
    if isinstance(tree, exp.Select) and tree.args.get("limit") is None:
        tree = tree.limit(max_rows)
    out_sql = tree.sql(dialect=dialect)

    if hits:
        return GuardResult(
            "needs_approval", out_sql,
            [f"Query reads sensitive column(s): {', '.join(sorted(hits))}."],
            tables=sorted(used), sensitive_columns=sorted(hits),
        )
    return GuardResult("allow", out_sql, tables=sorted(used))
