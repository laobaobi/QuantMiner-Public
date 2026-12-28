"""Descriptive alerts at actual decision times. Never send orders or modify weights."""

import math
import statistics
from dataclasses import dataclass
from datetime import date

from quantminer.allocation import due

WINDOWS = (20, 60, 120)


@dataclass(frozen=True)
class Sampling:
    days: list[date]
    scheduled: list[date]
    # A label is counted only if its exact session has elapsed.
    matured: dict[str, str]


def exits_for_sessions(sessions, selected, horizon):
    """Use the next h observed trading sessions, including days with no forecasts."""
    if type(horizon) is not int or horizon <= 0:
        raise ValueError("预测期限必须为正整数")
    if list(sessions) != sorted(set(sessions)):
        raise ValueError("样本外日历无效")
    return {
        str(sessions[i]): str(sessions[i + horizon])
        for i in selected
        if i + horizon < len(sessions)
    }


def schedule(days, spec):
    gated = spec.model != "rank" or spec.holdout_only
    observed = [d for d in days if not gated or d > spec.validation_end]
    indices = [i for i, d in enumerate(observed) if due(spec, i, d, observed[i - 1] if i else None)]
    dates = [observed[i] for i in indices]
    exits = exits_for_sessions(observed, indices, spec.horizon)
    return Sampling(observed, dates, exits)


def metrics(rows):
    values = [v for v in rows if v is not None]
    mean = statistics.fmean(values) if values else None
    sd = statistics.stdev(values) if len(values) > 1 else None
    return {
        "expected": len(rows),
        "n": len(values),
        "mean": mean,
        "positive": sum(v > 0 for v in values) / len(values) if values else None,
        "ir": mean / sd if sd is not None and sd > 1e-12 else None,
    }


def status(recent, previous, sign):
    if recent["expected"] < 20 or recent["n"] < 16:
        return "short"
    if not sign:
        return "unsigned"
    score = recent["mean"]
    established = previous["n"] >= 16
    if score <= 0:
        return "review" if established and previous["mean"] <= 0 else "warning"
    if established and score < previous["mean"] * 0.5:
        return "watch"
    return "normal"


def observe(sample, rows, sign, *, name):
    rank = {d["date"]: d["rank_ic"] for d in rows}
    if len(rank) != len(rows):
        raise ValueError("重复评价日期")
    series = []
    latest = None
    for day in sample.matured:
        item = rank.get(day)
        if item is not None and math.isfinite(item):
            series.append(item * (sign or 1))
            latest = day
        else:
            series.append(None)
    stats = {str(n): metrics(series[-n:]) for n in WINDOWS}
    recent = stats["20"]
    previous = metrics(series[-40:-20])
    return {
        "name": name,
        "direction": sign,
        "state": status(recent, previous, sign),
        "latest": latest,
        "diagnosed_on": sample.matured.get(latest),
        "windows": stats,
        "previous": previous,
        "valid": sum(x is not None for x in series),
    }


def summarize(sample, all_signals, individual):
    return {
        "scheduled": len(sample.scheduled),
        "matured": len(sample.matured),
        "pending": len(sample.scheduled) - len(sample.matured),
        "through": str(sample.days[-1]) if sample.days else None,
        "rows": [observe(sample, all_signals, 1, name="__score__"), *individual],
    }
