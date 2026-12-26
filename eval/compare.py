"""Execution-accuracy comparison: do two result sets hold the same data?

Column names and row order are ignored. The prediction may contain extra
columns as long as the gold columns appear among them (in any order).
"""
from __future__ import annotations

from collections import Counter
from itertools import combinations, permutations


def _norm(v):
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, float):
        v = round(v, 2)
        return int(v) if v.is_integer() else v
    if isinstance(v, str):
        return v.strip()
    return v


def _row(r, idxs):
    return tuple(_norm(r[i]) for i in idxs)


def results_match(pred_rows: list[tuple], gold_rows: list[tuple], ordered: bool = False) -> bool:
    if len(pred_rows) != len(gold_rows):
        return False
    if not gold_rows:
        return True
    k, n = len(gold_rows[0]), len(pred_rows[0])
    if n < k:
        return False
    gold = [_row(r, range(k)) for r in gold_rows]
    gold_counter = Counter(gold)
    # Cheap path first: same column order. Then any ordered selection of k columns.
    candidates = [tuple(range(k))]
    if n <= 8:
        candidates += [p for c in combinations(range(n), k) for p in permutations(c)]
    seen = set()
    for idxs in candidates:
        if idxs in seen:
            continue
        seen.add(idxs)
        proj = [_row(r, idxs) for r in pred_rows]
        if (proj == gold) if ordered else (Counter(proj) == gold_counter):
            return True
    return False
