"""Describe out-of-sample model output distributions without looking at future returns."""

from __future__ import annotations

import numpy as np

DAYS = 20
MIN_ROWS = 100
THRESHOLD = 0.25


def cuts(values):
    """Fixed reference quantiles. Include both tails even for a constant reference."""
    edges = np.unique(np.quantile(values, np.arange(1, 10) / 10))
    if len(edges) == 1:
        edges = np.array([edges[0], np.nextafter(edges[0], np.inf)])
    return edges


def frequencies(values, edges):
    counts = np.bincount(np.searchsorted(edges, values, side="right"), minlength=len(edges) + 1)
    return (counts + 0.5) / (len(values) + 0.5 * len(counts))


def distance(reference, current):
    """Symmetric population stability index on the same, smoothed bin counts."""
    return round(float(np.sum((current - reference) * np.log(current / reference))), 9)


def distribution(combined, sessions, windows):
    """Twenty-session blocks, tied to the research calendar, never to a random split.

    The first complete, non-sparse block anchors subsequent comparisons. Later
    refits can also change scores, so changes of fitted model IDs are visible.
    Fitted models are not called again, even for custom prediction functions.
    """
    scores = combined["score"].to_numpy()
    dates = combined["trade_date"].to_numpy()
    if len(scores) != len(dates) or not np.isfinite(scores).all() or np.isnat(dates).any():
        raise ValueError("预测样本包含缺失日期或非有限分数")
    calendar = np.array(sessions, dtype="datetime64[D]")
    if not len(calendar) or np.any(calendar[1:] <= calendar[:-1]) or np.isnat(calendar).any():
        raise ValueError("预测监控需要连续有序的研究日历")
    if np.any(dates[1:] < dates[:-1]) or not np.isin(dates, calendar).all():
        raise ValueError("预测日期失序或不在样本外日历中")
    rows = []
    edges = None
    base = None
    ref_at = None
    anchor_models = set()
    by_day = {}
    for w in windows:
        a, b = w["first"], w["last"]
        lo = int(np.searchsorted(calendar, np.datetime64(a)))
        hi = int(np.searchsorted(calendar, np.datetime64(b), side="right"))
        if hi <= lo or str(calendar[lo]) != a or str(calendar[hi - 1]) != b:
            raise ValueError("训练批次边界不在样本外日历中")
        for index in range(lo, hi):
            if index in by_day:
                raise ValueError("预测批次存在重复交易日")
            by_day[index] = w["id"]
    if any(int(idx) not in by_day for idx in np.searchsorted(calendar, np.unique(dates))):
        raise ValueError("部分预测缺少训练批次")
    positions = np.searchsorted(dates, calendar)
    for i in range(0, len(calendar), DAYS):
        j = min(len(calendar), i + DAYS)
        stop = positions[j] if j < len(calendar) else len(scores)
        values = scores[positions[i] : stop]
        actual = len(np.unique(dates[positions[i] : stop]))
        ids = list(dict.fromkeys(by_day[k] for k in range(i, j) if k in by_day))
        full = actual == DAYS and len(values) >= MIN_ROWS
        psi = None
        if not full:
            state = "short"
        elif edges is None:
            state = "reference"
            edges = cuts(values)
            base = frequencies(values, edges)
            ref_at = str(calendar[j - 1])
            anchor_models = set(ids)
        else:
            psi = distance(base, frequencies(values, edges))
            state = "review" if psi > THRESHOLD else "observed"
        if len(values):
            q = np.quantile(values, [0.1, 0.5, 0.9]).tolist()
        else:
            q = [None] * 3
        rows.append(
            {
                "first": str(calendar[i]),
                "last": str(calendar[j - 1]),
                "days": actual,
                "n": len(values),
                "low": q[0],
                "median": q[1],
                "high": q[2],
                "psi": psi,
                "status": state,
                "models": ids,
                "refitted": bool(ref_at and set(ids) != anchor_models),
            }
        )
    return {
        "days": DAYS,
        "min_rows": MIN_ROWS,
        "threshold": THRESHOLD,
        "reference": ref_at,
        "alerts": sum(x["status"] == "review" for x in rows),
        "rows": rows,
    }
