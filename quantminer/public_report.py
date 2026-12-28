"""One output contract shared by preview, review and the offline portfolio.

Only a successful backtest or historical portfolio is eligible. The caller checks
the job type and state. Everything below starts with parsed JSON, never a user
supplied template, attachment, file name or raw job ID.
"""

import math
from datetime import date
from itertools import combinations

from quantminer.spec import INDICES

LABEL = "QuantMiner · 历史模拟"
DISCLOSURE = "历史模拟结果，含设定费用，基准为价格指数。仅供研究，未接入真实交易。"
WARNINGS = (
    "有未核实的估值或权益变化，仅作排查。",
    "部分税前分红计入应收，未按现金再投资。",
    "固定样本可能存在选择和存续偏差。",
)
_ALLOWED = {
    DISCLOSURE + "".join(parts)
    for n in range(len(WARNINGS) + 1)
    for parts in combinations(WARNINGS, n)
}
_ERROR = "展示数据口径不完整或不一致，请重新核对历史报告。"


def _day(value):
    if type(value) is not str or len(value) != 10:
        raise ValueError(_ERROR)
    result = date.fromisoformat(value)
    if result.isoformat() != value:
        raise ValueError(_ERROR)
    return result


def _rate(value, low=-1, high=10_000):
    if type(value) not in (float, int) or not low <= value <= high or not math.isfinite(value):
        raise ValueError(_ERROR)
    return round(value, 7) or 0.0


def _clean(raw):
    # Do not forward arbitrary metadata, identifiers, absolute costs or free text.
    if type(raw) is not dict or type(raw["metrics"]) is not dict:
        raise ValueError(_ERROR)
    code, notice = raw["benchmark_code"], raw["notice"]
    if (
        type(code) is not str
        or code not in INDICES
        or type(notice) is not str
        or notice not in _ALLOWED
    ):
        raise ValueError(_ERROR)

    m = raw["metrics"]
    start, end = _day(m["start"]), _day(m["end"])
    days = m["days"]
    source = raw["curve"]
    if (
        type(days) is not int
        or not 1 <= days <= (end - start).days + 1
        or type(source) is not list
        or len(source) != days
    ):
        raise ValueError(_ERROR)

    curve = []
    previous = None
    peak = 1.0
    trough = 0.0
    for pair in source:
        if type(pair) is not list or len(pair) != 2:
            raise ValueError(_ERROR)
        d, net = _day(pair[0]), _rate(pair[1])
        if previous is not None and d <= previous:
            raise ValueError(_ERROR)
        previous = d
        curve.append([d.isoformat(), net])
        peak = max(peak, 1 + net)
        trough = min(trough, (1 + net) / peak - 1)

    result = _rate(m["return"])
    reference = _rate(m["benchmark"])
    gap = _rate(m["excess"], -10_001, 10_001)
    drawdown = _rate(m["max_drawdown"], -1, 0)
    if (
        curve[0][0] != start.isoformat()
        or curve[-1][0] != end.isoformat()
        or abs(curve[-1][1] - result) > 3e-7
        or abs(result - reference - gap) > 3e-7
        or abs(trough - drawdown) > 3e-7
    ):
        raise ValueError(_ERROR)

    metrics = {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "days": days,
        "return": result,
        "benchmark": reference,
        "excess": gap,
        "max_drawdown": drawdown,
        "win_rate": _rate(m["win_rate"], 0, 1),
        "sharpe": None if m["sharpe"] is None else _rate(m["sharpe"], -10_000, 10_000),
    }
    return {
        "label": LABEL,
        "benchmark_code": code,
        "metrics": metrics,
        "curve": curve,
        "notice": notice,
    }


def clean(raw):
    """Fail closed. Do not include the invalid field or its value in an error."""
    try:
        return _clean(raw)
    except (KeyError, IndexError, TypeError, ValueError, OverflowError):
        raise ValueError(_ERROR) from None


def from_result(result):
    """Project an already-authorized simulation. No absolute cash amounts."""
    try:
        caution = []
        if result.get("account_checks", {}).get("exceptions"):
            caution.append(WARNINGS[0])
        if any(t["gross"] and not t.get("payment") for t in result.get("actions", [])):
            caution.append(WARNINGS[1])
        if any(p.get("declared") for p in result["spec"]["pools"].values()) or any(
            p.get("declared")
            for s in result.get("strategies", {}).values()
            for p in s["pools"].values()
        ):
            caution.append(WARNINGS[2])
        return clean(
            {
                "benchmark_code": result["spec"]["benchmark"],
                "metrics": result["summary"],
                "curve": [[x["date"], x["net"]] for x in result["daily"]],
                "notice": DISCLOSURE + "".join(caution),
            }
        )
    except (KeyError, AttributeError, TypeError, ValueError, OverflowError):
        raise ValueError(_ERROR) from None
