"""Pick a chart type from the shape of a result and render it (matplotlib, no pyplot)."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

_DATE = re.compile(r"^\d{4}([-/]\d{2}){0,2}([ T]\d{2}:\d{2}(:\d{2})?)?$")
_ID_NAME = re.compile(r"(^id$|_id$|Id$|ID$)")
PALETTE = ["#2f6fdd", "#e8833a", "#3aa675", "#8e5bd6"]


@dataclass
class ChartSpec:
    kind: str  # line | bar | barh | scatter
    x: str
    ys: list[str]
    title: str = ""


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _kind(name: str, values: list) -> str:
    vals = [v for v in values if v is not None]
    if not vals:
        return "empty"
    if all(_is_num(v) for v in vals):
        if re.search(r"year|yr", name, re.I) and all(float(v).is_integer() and 1900 <= v <= 2100 for v in vals):
            return "temporal"
        if _ID_NAME.search(name):
            return "category"
        return "numeric"
    if all(isinstance(v, str) and _DATE.match(v.strip()) for v in vals):
        return "temporal"
    return "category"


def choose_chart(columns: list[str], rows: list[tuple], max_categories: int = 30) -> ChartSpec | None:
    if len(rows) < 2 or len(columns) < 2:
        return None
    kinds = [_kind(c, [r[i] for r in rows]) for i, c in enumerate(columns)]
    temporal = [i for i, k in enumerate(kinds) if k == "temporal"]
    numeric = [i for i, k in enumerate(kinds) if k == "numeric"]
    category = [i for i, k in enumerate(kinds) if k == "category"]
    # Prefer human-readable category names over identifiers.
    category.sort(key=lambda i: (bool(_ID_NAME.search(columns[i])), not bool(re.search(r"name|title|label|category|country",columns[i],re.I))))
    title = f"{', '.join(columns[i] for i in numeric[:3])} by {columns[(temporal or category or [0])[0]]}" if numeric else ""
    if temporal and numeric:
        return ChartSpec("line", columns[temporal[0]], [columns[i] for i in numeric[:3]], title)
    if category and numeric:
        labels = [str(r[category[0]]) for r in rows[:max_categories]]
        kind = "barh" if len(labels) > 8 or max(len(s) for s in labels) > 14 else "bar"
        return ChartSpec(kind, columns[category[0]], [columns[i] for i in numeric[:3]], title)
    if len(numeric) >= 2:
        return ChartSpec("scatter", columns[numeric[0]], [columns[numeric[1]]], f"{columns[numeric[1]]} vs {columns[numeric[0]]}")
    return None


def _num(v) -> float:
    return float(v) if _is_num(v) else math.nan


def render(spec: ChartSpec, columns: list[str], rows: list[tuple], max_categories: int = 30):
    from matplotlib.figure import Figure

    idx = {c: i for i, c in enumerate(columns)}
    rows = rows[:max_categories] if spec.kind in ("bar", "barh") else rows
    xs = [r[idx[spec.x]] for r in rows]
    fig = Figure(figsize=(8, 4.2), dpi=110)
    ax = fig.subplots()
    n = len(spec.ys)

    if spec.kind == "scatter":
        ax.scatter([_num(v) for v in xs], [_num(r[idx[spec.ys[0]]]) for r in rows], color=PALETTE[0], alpha=0.75)
        ax.set_xlabel(spec.x)
        ax.set_ylabel(spec.ys[0])
    elif spec.kind == "line":
        pos = list(range(len(xs)))
        for k, y in enumerate(spec.ys):
            ax.plot(pos, [_num(r[idx[y]]) for r in rows], marker="o", ms=3.5, lw=2, color=PALETTE[k % 4], label=y)
        step = max(1, math.ceil(len(xs) / 12))
        ax.set_xticks(pos[::step])
        ax.set_xticklabels([str(x) for x in xs][::step], rotation=35, ha="right")
        ax.set_xlabel(spec.x)
    elif spec.kind == "barh":
        h = 0.8 / n
        pos = list(range(len(xs)))
        for k, y in enumerate(spec.ys):
            ax.barh([p + k * h for p in pos], [_num(r[idx[y]]) for r in rows], height=h, color=PALETTE[k % 4], label=y)
        ax.set_yticks([p + h * (n - 1) / 2 for p in pos])
        ax.set_yticklabels([str(x) for x in xs])
        ax.invert_yaxis()
        ax.set_ylabel(spec.x)
    else:  # bar
        w = 0.8 / n
        pos = list(range(len(xs)))
        for k, y in enumerate(spec.ys):
            bars = ax.bar([p + k * w for p in pos], [_num(r[idx[y]]) for r in rows], width=w, color=PALETTE[k % 4], label=y)
            if n == 1 and len(xs) <= 15:
                ax.bar_label(bars, fmt="%g", fontsize=8, padding=2)
        ax.set_xticks([p + w * (n - 1) / 2 for p in pos])
        ax.set_xticklabels([str(x) for x in xs], rotation=25, ha="right")
        ax.set_xlabel(spec.x)

    if n > 1:
        ax.legend(frameon=False)
    elif spec.kind != "scatter":
        (ax.set_xlabel if spec.kind == "barh" else ax.set_ylabel)(spec.ys[0])
    ax.set_title(spec.title, fontsize=11, loc="left")
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.grid(axis="x" if spec.kind == "barh" else "y", alpha=0.25)
    fig.tight_layout()
    return fig
