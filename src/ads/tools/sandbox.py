"""Controlled Python execution for the Python (statistics) agent.

Defence in depth:
  1. Static AST policy  – import allow-list, no file/network/system builtins,
                          no dunder attribute access, no pandas/numpy file I/O.
  2. Restricted runtime – curated ``__builtins__`` and an import hook that only
                          admits allow-listed modules.
  3. OS isolation       – separate ``python -I`` process, empty temp working dir,
                          scrubbed env, CPU / memory / file-size rlimits, wall
                          clock timeout. In Docker the API container also runs
                          as a non-root user (see Dockerfile).
For hostile multi-tenant use, run the subprocess inside gVisor/Firecracker; the
interface here does not change.

Contract for generated code: inputs arrive as ``dfs: dict[str, DataFrame]``
keyed by upstream task id; the code must assign its output to ``result``.
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import tempfile
import textwrap
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

ALLOWED_IMPORTS = {
    "pandas", "numpy", "scipy", "math", "statistics", "json", "datetime", "collections",
    "itertools", "functools", "re", "decimal", "fractions", "operator", "string",
}
FORBIDDEN_NAMES = {
    "open", "exec", "eval", "compile", "__import__", "globals", "locals", "vars", "input",
    "breakpoint", "exit", "quit", "getattr", "setattr", "delattr", "memoryview", "help",
    "dir", "classmethod", "staticmethod", "super", "type", "object",
}
FORBIDDEN_ATTRS = {
    "os", "sys", "subprocess", "builtins", "importlib", "system", "popen", "spawn", "fork",
    "to_csv", "to_parquet", "to_pickle", "to_sql", "to_excel", "to_feather", "to_hdf",
    "to_stata", "to_clipboard", "to_orc", "to_html", "read_csv", "read_parquet", "read_pickle",
    "read_sql", "read_excel", "read_json", "read_html", "read_feather", "read_hdf", "read_fwf",
    "read_table", "read_clipboard", "read_xml", "read_orc", "read_sas", "read_spss",
    "read_stata", "load", "save", "savez", "savetxt", "loadtxt", "fromfile", "tofile",
    "genfromtxt", "memmap", "ctypeslib", "f2py", "testing",
}


class PolicyViolation(ValueError):
    pass


def strip_fences(text: str) -> str:
    """Remove ```python ... ``` wrappers that models often add around code."""
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else ""
        if t.rstrip().endswith("```"):
            t = t.rstrip()[:-3]
    return t.strip("\n")


def validate_code(code: str) -> None:
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        raise PolicyViolation(f"SyntaxError: {e.msg} (line {e.lineno})") from e
    problems: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name.split(".")[0] not in ALLOWED_IMPORTS:
                    problems.append(f"import of '{a.name}' is not allowed")
        elif isinstance(node, ast.ImportFrom):
            if (node.module or "").split(".")[0] not in ALLOWED_IMPORTS or node.level:
                problems.append(f"import from '{node.module}' is not allowed")
        elif isinstance(node, ast.Name) and node.id in FORBIDDEN_NAMES:
            problems.append(f"use of '{node.id}' is not allowed")
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__") or node.attr in FORBIDDEN_ATTRS:
                problems.append(f"attribute '.{node.attr}' is not allowed")
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            problems.append("global/nonlocal statements are not allowed")
    if not any(isinstance(n, ast.Name) and n.id == "result" and isinstance(n.ctx, ast.Store)
               for n in ast.walk(tree)):
        problems.append("code must assign its output to a variable named `result`")
    if problems:
        raise PolicyViolation("; ".join(sorted(set(problems))))


_RUNNER = textwrap.dedent(r'''
    import json, sys
    sys.path[:0] = json.loads(sys.argv[1])  # -I drops site-packages; add them back explicitly
    import math, builtins, traceback, io, contextlib
    import numpy as np, pandas as pd

    ALLOWED = set(json.loads(sys.argv[2]))
    _real_import = builtins.__import__
    def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
        if level or name.split(".")[0] not in ALLOWED:
            raise ImportError(f"import of {name!r} is blocked in the sandbox")
        return _real_import(name, globals, locals, fromlist, level)

    SAFE = {k: getattr(builtins, k) for k in (
        "abs all any bool dict divmod enumerate filter float format frozenset hash int isinstance "
        "issubclass iter len list map max min next pow print range repr reversed round set slice "
        "sorted str sum tuple zip ValueError TypeError KeyError IndexError ZeroDivisionError "
        "Exception ArithmeticError RuntimeError StopIteration AssertionError True False None "
        "NotImplementedError callable chr ord bin hex oct complex bytes"
    ).split()}
    SAFE["__import__"] = _safe_import

    def to_jsonable(v, depth=0):
        if depth > 6:
            return repr(v)[:200]
        if isinstance(v, pd.Series):
            v = v.to_frame(v.name or "value").reset_index()
        if isinstance(v, pd.DataFrame):
            df = v.reset_index() if not isinstance(v.index, pd.RangeIndex) else v
            df.columns = [str(c) for c in df.columns]
            head = df.head(200)
            return {"__table__": True, "n_rows": int(len(df)), "columns": list(head.columns),
                    "rows": json.loads(head.to_json(orient="values", date_format="iso", default_handler=str))}
        if isinstance(v, dict):
            return {str(k): to_jsonable(x, depth + 1) for k, x in v.items()}
        if isinstance(v, (list, tuple, set)):
            return [to_jsonable(x, depth + 1) for x in list(v)[:500]]
        if isinstance(v, np.ndarray):
            return to_jsonable(v.tolist(), depth + 1)
        if isinstance(v, (np.integer,)):
            return int(v)
        if isinstance(v, (np.floating, float)):
            f = float(v)
            return None if math.isnan(f) or math.isinf(f) else f
        if isinstance(v, (np.bool_,)):
            return bool(v)
        if isinstance(v, (int, str, bool)) or v is None:
            return v
        if hasattr(v, "isoformat"):
            return v.isoformat()
        return repr(v)[:500]

    def main():
        spec = json.loads(open("inputs.json").read())
        dfs = {k: pd.read_parquet(p) for k, p in spec.items()}
        code = open("code.py").read()
        ns = {"__builtins__": SAFE, "pd": pd, "np": np, "dfs": dfs}
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                exec(compile(code, "<agent_code>", "exec"), ns)
            if "result" not in ns:
                raise RuntimeError("code did not define `result`")
            res = ns["result"]
            payload = {"ok": True, "result": to_jsonable(res), "stdout": out.getvalue()[-4000:]}
            if isinstance(res, (pd.DataFrame, pd.Series)):
                df = res.to_frame() if isinstance(res, pd.Series) else res
                df = df.reset_index() if not isinstance(df.index, pd.RangeIndex) else df
                df.columns = [str(c) for c in df.columns]
                df.to_parquet("result.parquet")
                payload["has_table"] = True
        except BaseException as e:
            tb = traceback.format_exc().splitlines()
            agent_tb = [l for l in tb if "<agent_code>" in l]
            payload = {"ok": False, "error": f"{type(e).__name__}: {e}",
                       "where": agent_tb[-1].strip() if agent_tb else "", "stdout": out.getvalue()[-2000:]}
        open("result.json", "w").write(json.dumps(payload, default=str))

    main()
''')


@dataclass
class SandboxResult:
    ok: bool
    result: object = None
    stdout: str = ""
    error: str = ""
    table: pd.DataFrame | None = field(default=None, repr=False)


def _site_paths() -> list[str]:
    return [p for p in sys.path if p and ("site-packages" in p or "dist-packages" in p or p.endswith(".zip")
                                          or "lib/python" in p)]


def _limits(cpu_s: int, mem_mb: int):
    def apply():  # runs in the child before exec
        import resource

        # each limit is best-effort: macOS, for example, rejects RLIMIT_AS; the wall-clock
        # timeout and the static policy still apply everywhere
        for lim, val in ((resource.RLIMIT_CPU, (cpu_s, cpu_s + 1)),
                         (resource.RLIMIT_AS, (mem_mb * 2**20, mem_mb * 2**20)),
                         (resource.RLIMIT_FSIZE, (200 * 2**20, 200 * 2**20))):
            try:
                resource.setrlimit(lim, val)
            except (ValueError, OSError):
                pass
        os.setsid()

    return apply


def run_python(
    code: str,
    inputs: dict[str, pd.DataFrame],
    timeout_s: int = 30,
    memory_mb: int = 1024,
) -> SandboxResult:
    code = strip_fences(code)
    try:
        validate_code(code)
    except PolicyViolation as e:
        return SandboxResult(ok=False, error=f"PolicyViolation: {e}")

    with tempfile.TemporaryDirectory(prefix="ads_sbx_") as tmp:
        t = Path(tmp)
        spec = {}
        for k, df in inputs.items():
            p = t / f"in_{len(spec)}.parquet"
            df.to_parquet(p)
            spec[k] = p.name
        (t / "inputs.json").write_text(json.dumps(spec))
        (t / "code.py").write_text(code)
        (t / "runner.py").write_text(_RUNNER)
        env = {
            "PATH": "/usr/bin:/bin", "HOME": tmp, "MPLBACKEND": "Agg", "PYTHONHASHSEED": "0",
            "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "MKL_NUM_THREADS": "1",
            # the default Arrow allocator reserves ~1 GB of address space, which alone can hit RLIMIT_AS
            "ARROW_DEFAULT_MEMORY_POOL": "system",
        }
        try:
            proc = subprocess.run(
                [sys.executable, "-I", "-S", "runner.py", json.dumps(_site_paths()), json.dumps(sorted(ALLOWED_IMPORTS))],
                cwd=tmp, env=env, capture_output=True, text=True, timeout=timeout_s,
                preexec_fn=_limits(timeout_s, memory_mb),
            )
        except subprocess.TimeoutExpired:
            return SandboxResult(ok=False, error=f"TimeoutError: execution exceeded {timeout_s}s")
        rj = t / "result.json"
        if not rj.exists():
            import signal

            if proc.returncode == -signal.SIGXCPU:
                return SandboxResult(ok=False, error=f"TimeoutError: CPU time limit of {timeout_s}s exceeded")
            if proc.returncode == -signal.SIGKILL:
                return SandboxResult(ok=False, error="MemoryError: process killed (resource limit)")
            err = (proc.stderr or "").strip().splitlines()
            return SandboxResult(ok=False, error="SandboxCrash: " + (err[-1] if err else f"exit code {proc.returncode}"))
        payload = json.loads(rj.read_text())
        if not payload["ok"]:
            msg = payload["error"] + (f" at {payload['where']}" if payload.get("where") else "")
            return SandboxResult(ok=False, error=msg, stdout=payload.get("stdout", ""))
        table = pd.read_parquet(t / "result.parquet") if payload.get("has_table") else None
        return SandboxResult(ok=True, result=payload["result"], stdout=payload.get("stdout", ""), table=table)
