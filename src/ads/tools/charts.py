"""Deterministic chart rendering from a declarative ChartSpec.

The Visualization agent never writes plotting code — it emits a validated
ChartSpec and this module renders it. That removes a whole class of failures
(arbitrary code, dual axes, rainbow palettes) and makes charts reproducible.
"""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.ticker as mticker  # noqa: E402
import pandas as pd  # noqa: E402

# Validated categorical order (CVD-checked), assigned in fixed order, never cycled.
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
INK, INK2, GRID = "#191919", "#666666", "#e6e6e6"
MAX_SERIES = len(SERIES)


class ChartError(ValueError):
    pass


def _fold_other(df: pd.DataFrame, series: str, y: str) -> pd.DataFrame:
    """More than 8 series -> keep the top 7 by total, fold the rest into 'Other'."""
    totals = df.groupby(series)[y].sum().abs().sort_values(ascending=False)
    keep = set(totals.index[: MAX_SERIES - 1])
    df = df.copy()
    df[series] = df[series].where(df[series].isin(keep), "Other")
    return df


def _fmt_axis(ax, axis: str) -> None:
    def f(v, _):
        a = abs(v)
        if a >= 1e9:
            return f"{v / 1e9:.1f}B"
        if a >= 1e6:
            return f"{v / 1e6:.1f}M"
        if a >= 1e3:
            return f"{v / 1e3:.0f}k"
        return f"{v:g}"

    (ax.yaxis if axis == "y" else ax.xaxis).set_major_formatter(mticker.FuncFormatter(f))


def render_chart(spec: dict, df: pd.DataFrame, out_path: str | Path) -> Path:
    """Render, turning *any* failure into a ChartError the Viz agent can read and repair."""
    try:
        return _render(spec, df, out_path)
    except ChartError:
        raise
    except Exception as e:  # noqa: BLE001 - pandas/matplotlib errors on odd specs
        plt.close("all")
        raise ChartError(f"Could not render this spec ({type(e).__name__}: {e}). "
                         f"Use x = a category/date column, y = numeric columns. Columns: {list(df.columns)}") from e


def _render(spec: dict, df: pd.DataFrame, out_path: str | Path) -> Path:
    kind = spec["chart_type"]
    x, ys, series = spec["x"], list(spec["y"]), spec.get("series")
    if series == x:
        series = None  # a common model mistake; grouping by the x column is a no-op
    if x in ys:
        raise ChartError(f"Column '{x}' cannot be both x and y.")
    missing = [c for c in [x, *ys, *([series] if series else [])] if c not in df.columns]
    if missing:
        raise ChartError(f"Columns {missing} not in data. Available: {list(df.columns)}")
    if df.empty:
        raise ChartError("Input table is empty.")
    if series and len(ys) != 1:
        raise ChartError("When `series` is set, `y` must contain exactly one column.")
    for c in ys:
        if not pd.api.types.is_numeric_dtype(df[c]):
            raise ChartError(f"y column '{c}' is not numeric (dtype {df[c].dtype}).")

    d = df.copy()
    if kind in ("line", "scatter") and not pd.api.types.is_numeric_dtype(d[x]):
        try:
            d[x] = pd.to_datetime(d[x])
        except (ValueError, TypeError):
            pass
    if series and d[series].nunique() > MAX_SERIES:
        d = _fold_other(d, series, ys[0])
        d = d.groupby([x, series], as_index=False)[ys[0]].sum()

    if series:
        wide = d.pivot_table(index=x, columns=series, values=ys[0], aggfunc="sum").sort_index()
    else:
        wide = d.set_index(x)[ys]
        if kind in ("line", "scatter"):
            wide = wide.sort_index()
    if kind == "barh" and spec.get("sort", True) and wide.shape[1] == 1:
        wide = wide.sort_values(wide.columns[0])
    if wide.shape[1] > MAX_SERIES:
        raise ChartError(f"At most {MAX_SERIES} y series per chart; got {wide.shape[1]}.")

    plt.rcParams.update({"font.size": 10, "font.family": "DejaVu Sans"})
    fig, ax = plt.subplots(figsize=(8, 4.2), dpi=150)
    colors = SERIES[: wide.shape[1]]

    if kind == "line":
        for i, col in enumerate(wide.columns):
            ax.plot(wide.index, wide[col], color=colors[i], lw=2, marker="o", ms=4, label=str(col))
    elif kind == "scatter":
        for i, col in enumerate(wide.columns):
            ax.scatter(wide.index, wide[col], color=colors[i], s=36, edgecolor="white", lw=1.5, label=str(col))
    elif kind in ("bar", "stacked_bar", "barh"):
        n = wide.shape[1]
        pos = range(len(wide))
        if kind == "stacked_bar":
            bottom_pos = pd.Series(0.0, index=wide.index)
            bottom_neg = pd.Series(0.0, index=wide.index)
            for i, col in enumerate(wide.columns):
                v = wide[col].fillna(0)
                base = bottom_pos.where(v >= 0, bottom_neg)
                ax.bar(pos, v, bottom=base, color=colors[i], width=0.7, edgecolor="white", lw=1, label=str(col))
                bottom_pos += v.clip(lower=0)
                bottom_neg += v.clip(upper=0)
        else:
            w = 0.8 / n
            for i, col in enumerate(wide.columns):
                offs = [p - 0.4 + w * (i + 0.5) for p in pos]
                if kind == "barh":
                    ax.barh(offs, wide[col], height=w * 0.92, color=colors[i], label=str(col))
                else:
                    ax.bar(offs, wide[col], width=w * 0.92, color=colors[i], label=str(col))
        labels = [_short(v, 28 if kind == "barh" else 18) for v in wide.index]
        if kind == "barh":
            ax.set_yticks(list(pos), labels)
            ax.axvline(0, color=INK2, lw=0.8)
        else:
            ax.set_xticks(list(pos), labels, rotation=30 if len(labels) > 6 else 0, ha="right" if len(labels) > 6 else "center")
            ax.axhline(0, color=INK2, lw=0.8)
        # selective direct labels: only when there are few bars in a single series
        if n == 1 and len(wide) <= 8 and kind != "stacked_bar":
            col = wide.columns[0]
            for p, v in zip(pos, wide[col]):
                txt = _num(v)
                if kind == "barh":
                    ax.annotate(txt, (v, p), xytext=(4 if v >= 0 else -4, 0), textcoords="offset points",
                                va="center", ha="left" if v >= 0 else "right", color=INK, fontsize=9)
                else:
                    ax.annotate(txt, (p, v), xytext=(0, 3 if v >= 0 else -10), textcoords="offset points",
                                ha="center", color=INK, fontsize=9)
    else:
        raise ChartError(f"Unsupported chart_type {kind}")

    _fmt_axis(ax, "x" if kind == "barh" else "y")
    if kind == "scatter" and pd.api.types.is_numeric_dtype(wide.index):
        _fmt_axis(ax, "x")
    ax.set_title(spec.get("title", ""), loc="left", color=INK, fontsize=12, fontweight="bold", pad=12)
    ax.set_xlabel(spec.get("x_label") or ("" if kind == "barh" else x), color=INK2)
    ax.set_ylabel(spec.get("y_label") or ("" if kind != "barh" else ""), color=INK2)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(GRID)
    ax.tick_params(colors=INK2)
    ax.grid(axis="x" if kind == "barh" else "y", color=GRID, lw=0.8)
    ax.set_axisbelow(True)
    if wide.shape[1] >= 2:
        ax.legend(frameon=False, fontsize=9, labelcolor=INK2, ncols=min(4, wide.shape[1]),
                  loc="upper left", bbox_to_anchor=(0, -0.14 if kind != "barh" else -0.08))
    fig.tight_layout()
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, facecolor="white")
    plt.close(fig)
    return out


def _short(v, n: int = 18) -> str:
    if hasattr(v, "strftime"):
        return v.strftime("%Y-%m")
    s = str(v)
    return s if len(s) <= n else s[: n - 1] + "…"


def _num(v) -> str:
    a = abs(v)
    if a >= 1e6:
        return f"{v / 1e6:.2f}M"
    if a >= 1e3:
        return f"{v / 1e3:.0f}k"
    if a < 1:
        return f"{v:.2f}"
    return f"{v:,.0f}"
