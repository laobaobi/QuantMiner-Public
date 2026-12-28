"""Every aggregate is derived from the same post-cost daily ledger."""

from collections import defaultdict
from datetime import date
from decimal import Decimal
import math
import numpy as np


def cash_noise(scale):
    # Statistic-only tolerance (yuan). Never round a fee, a price or the ledger.
    return max(1e-7, 4 * math.ulp(scale))


def breadth(observations):
    """One vote per symbol with exposure today, even if sold or marked flat."""
    positive = []
    negative = []
    total = 0
    for pnl, basis in observations:
        total += 1
        if basis > 0 and abs(pnl) > cash_noise(basis):
            (positive if pnl > 0 else negative).append(pnl / basis)
    return {
        "wins": len(positive),
        "losses": len(negative),
        "total": total,
        "avg_win": sum(positive) / len(positive) if positive else None,
        "avg_loss": sum(negative) / len(negative) if negative else None,
    }


def stats(rows):
    if not rows:
        return {}
    r = np.array([d["return"] for d in rows])
    b = np.array([d["benchmark"] for d in rows])
    nav = np.cumprod(1 + r)
    dd = nav / np.maximum.accumulate(np.maximum(1, nav)) - 1
    duration = peak = 0
    for x in dd:
        duration = duration + 1 if x < -1e-10 else 0
        peak = max(peak, duration)
    vol = r.std(ddof=1) if len(r) > 1 else 0
    # Dividends move from receivables to cash without earning another return.
    # The order of floating-point additions can leave a sub-cent residual.
    signs = np.array(
        [
            0 if abs(d["pnl"]) <= cash_noise(d["equity"]) else (1 if d["pnl"] > 0 else -1)
            for d in rows
        ]
    )
    win = r[signs > 0]
    loss = r[signs < 0]
    exposed = np.array([d["total"] > 0 for d in rows])
    exposed_days = int(exposed.sum())
    security_days = sum(d["total"] for d in rows)
    bm = float(np.prod(1 + b) - 1)
    excess = r - b
    tracking = excess.std(ddof=1) if len(r) > 1 else 0
    return {
        "days": len(rows),
        "start": rows[0]["date"],
        "end": rows[-1]["date"],
        "pnl": sum(x["pnl"] for x in rows),
        "return": float(nav[-1] - 1),
        "benchmark": bm,
        "excess": float(nav[-1] - 1 - bm),
        "annual": float(nav[-1] ** (242 / len(r)) - 1) if len(r) >= 20 and nav[-1] > 0 else None,
        "volatility": float(vol * np.sqrt(242)),
        "sharpe": float(r.mean() / vol * np.sqrt(242)) if vol > 1e-12 else None,
        "max_drawdown": float(dd.min()),
        "underwater_days": peak,
        "information_ratio": float(excess.mean() / tracking * np.sqrt(242))
        if tracking > 1e-12
        else None,
        "win_rate": float(len(win) / len(r)),
        "avg_win": float(win.mean()) if len(win) else None,
        "exposed_days": exposed_days,
        "exposed_win_rate": float((signs[exposed] > 0).mean()) if exposed_days else None,
        "security_days": security_days,
        "security_win_rate": sum(d["wins"] for d in rows) / security_days
        if security_days
        else None,
        "avg_loss": float(loss.mean()) if len(loss) else None,
        "payoff": float(-win.mean() / loss.mean()) if len(win) and len(loss) else None,
        "avg_holdings": sum(x["holdings"] for x in rows) / len(r),
        "avg_turnover": sum(x["turnover"] for x in rows) / len(r),
        "cost": sum(x["fees"] + x["slippage"] for x in rows),
        "commissions_tax": sum(x["fees"] for x in rows),
        "slippage": sum(x["slippage"] for x in rows),
    }


def categories(rows, key):
    bins = defaultdict(list)
    for r in rows:
        bins[key(r)].append(r)
    return {k: stats(v) for k, v in bins.items()}


def report(account, indices, spec, *, split=None):
    days = account.daily
    if not days:
        raise ValueError("没有可评价交易日")
    anchor = date.fromisoformat(days[0]["date"])
    bm = indices[spec.benchmark]
    sequence = sorted(bm)
    startidx = sequence.index(anchor)
    if not startidx:
        raise ValueError("基准缺前收")
    start = sequence[startidx - 1]
    reference = bm[start]
    dates = [date.fromisoformat(row["date"]) for row in days]
    valid = {k: x for k, x in indices.items() if all(d in x for d in [start, *dates])}
    last = reference
    split = split or spec.validation_end or spec.train_end
    index = {day: j for j, day in enumerate(sequence)}
    running = 0.0
    for i, (d, row) in enumerate(zip(dates, days, strict=True)):
        running += row["pnl"]
        # No external deposits/withdrawals are supported by this backtest.
        # Do not let an unrecorded transfer look like investment performance.
        tolerance = max(1e-5, 16 * math.ulp(max(spec.capital, row["equity"])))
        if any(
            not math.isclose(running, value, rel_tol=1e-12, abs_tol=tolerance)
            for value in (row["cumulative"], row["equity"] - spec.capital)
        ):
            raise AssertionError(f"{d} 累计净损益与账户权益不符，请核对资金出入")
        row["benchmark"] = bm[d] / last - 1
        last = bm[d]
        row["index_returns"] = {k: x[d] / x[start] - 1 for k, x in valid.items()}
        row["net"] = row["equity"] / spec.capital - 1
        row["excess"] = row["net"] - (bm[d] / reference - 1)
        j = index[d]
        row["regime"] = "未知"
        if j >= 20:
            # Exactly +/-3% stays in the middle bucket.
            current = 100 * Decimal(str(bm[d]))
            prior = Decimal(str(bm[sequence[j - 20]]))
            row["regime"] = (
                "上涨" if current > 103 * prior else "下跌" if current < 97 * prior else "震荡"
            )
        base = days[i - 20]["equity"] if i >= 20 else spec.capital
        row["rolling20"] = row["equity"] / base - 1 if i >= 19 else None
        row["split"] = ("样本内" if d <= split else "样本外") if split else "未划分"
    metrics = stats(days)
    metrics.update(
        {
            "trades": len(account.fills),
            "unfilled": len(account.rejected),
            "target_count": sum(p.count for p in spec.pools.values() if p.budget),
            "end_equity": days[-1]["equity"],
            "end_cash": days[-1]["cash"],
        }
    )
    byasset = defaultdict(float)
    byname = defaultdict(float)
    for r in account.ledger:
        byasset[r["group"]] += r["pnl"] + r["fees"] + r["slippage"]
        byname[r["code"]] += r["pnl"]
    costs = metrics["cost"]
    residual = metrics["pnl"] - (sum(byasset.values()) - costs)
    if not math.isclose(residual, 0, abs_tol=max(1e-4, spec.capital * 1e-10)):
        raise AssertionError("归因合计不符")
    # Keep "unsettled" as the legacy missing-payment-date count.
    dividends = [t for t in account.entitlements if t["gross"] > 0]
    missing = sum(not t.get("payment") for t in dividends)
    scheduled = sum(bool(t.get("payment")) and t["payment"] > days[-1]["date"] for t in dividends)
    return {
        "account_checks": {
            "exceptions": account.exceptions,
            "unsettled": missing,
            "scheduled_dividends": scheduled,
            "pending_dividends": scheduled + missing,
        },
        "summary": metrics,
        "daily": days,
        "trades": account.fills,
        "rejected": account.rejected,
        "positions": account.ledger,
        "actions": account.entitlements,
        "attribution": {
            "gross_by_pool": dict(byasset),
            "cost": -costs,
            "unexplained": residual,
            "net_by_symbol": dict(sorted(byname.items(), key=lambda x: -x[1])),
        },
        "regimes": categories(days, lambda r: r["regime"]),
        "splits": categories(days, lambda r: r["split"]),
        "months": categories(days, lambda r: r["date"][:7]),
        "years": categories(days, lambda r: r["date"][:4]),
    }
