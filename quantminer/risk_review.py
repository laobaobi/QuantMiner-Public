"""Historical measures from immutable net PnL, never used in order decisions."""

from collections import defaultdict
from itertools import combinations
from math import fsum, isclose, isfinite, sqrt

import numpy as np

from quantminer.paper_report import equal
from quantminer.performance import cash_noise
from quantminer.spec import POOL_NAMES

WINDOWS = {0, 20, 60, 120, 242}
YEAR = 242
MIN_RISK = 20
MIN_TAIL = 60


def window(days, until, length):
    if length not in WINDOWS:
        raise ValueError("历史窗口须为 20、60、120、242 个交易日或全部")
    if not days or sorted(set(days)) != days or until not in days:
        raise ValueError("请选择已结算日期，账本日期不可重复或倒序")
    stop = days.index(until) + 1
    return max(0, stop - length) if length else 0, stop


def tail(returns):
    """Inverted empirical CDF at .95 and mean of the worst .05 probability mass."""
    n = len(returns)
    if n < MIN_TAIL:
        return {"var95": None, "es95": None}
    losses = sorted((-float(x) for x in returns), reverse=True)
    k, rem = divmod(n, 20)
    es = (20 * fsum(losses[:k]) + rem * losses[k]) / n
    return {"var95": losses[k], "es95": es}


def _center(values):
    values = np.asarray(values, dtype=float)
    return values - values.mean()


def correlation(left, right):
    if len(left) < MIN_RISK:
        return None
    a, b = _center(left), _center(right)
    scale = float(np.linalg.norm(a) * np.linalg.norm(b))
    if scale <= 1e-22 or min(np.linalg.norm(a), np.linalg.norm(b)) <= 1e-11:
        return None
    return max(-1.0, min(1.0, float(a @ b) / scale))


def _summary(rows, returns, reference):
    n = len(rows)
    benchmark = None
    beta = None
    tracking = None
    corr = None
    if reference is not None:
        index = np.asarray(reference)
        if len(index) != n or not np.all(np.isfinite(index)) or (index <= -1).any():
            raise ValueError("基准序列无效或不完整")
        benchmark = float(np.prod(1 + index) - 1)
        if n >= MIN_RISK:
            corr = correlation(returns, index)
            b = _center(index)
            if float(b @ b) > 1e-22:
                beta = float(_center(returns) @ b) / float(b @ b)
            tracking = float((returns - index).std(ddof=1) * sqrt(YEAR))
    risk = float(returns.std(ddof=1) * sqrt(YEAR)) if n >= MIN_RISK else None
    nav = np.cumprod(1 + returns)
    dd = nav / np.maximum.accumulate(np.maximum(1, nav)) - 1
    return {
        "days": n,
        "first": rows[0]["date"],
        "last": rows[-1]["date"],
        "vol": risk,
        "pnl": fsum(r["pnl"] for r in rows),
        "net": float(nav[-1] - 1),
        "benchmark": benchmark,
        "beta": beta,
        "tracking": tracking,
        "correlation": corr,
        "worst_drawdown": float(dd.min()),
        **tail(returns),
    }


def _group_table(amounts, bases, returns, titles, exposure):
    """The Euler shares use realized net PnL / opening portfolio equity, not gross exposure."""
    corr = []
    rows = []
    x = {k: np.asarray(v) / bases for k, v in amounts.items()}
    centered = _center(returns)
    denom = float(centered @ centered)
    enough = len(bases) >= MIN_RISK
    vol = sqrt(denom * YEAR / (len(bases) - 1)) if enough else None
    for key in sorted(x):
        value = x[key]
        fraction = float(value @ centered) / denom if enough and denom > 1e-22 else None
        rows.append(
            {
                "key": key,
                "name": titles.get(key, key),
                "pnl": fsum(amounts[key]),
                "weight": exposure.get(key, 0.0),
                "risk_share": fraction,
                "vol_contribution": vol * fraction if fraction is not None else None,
            }
        )
    if (
        rows
        and enough
        and denom > 1e-22
        and not isclose(fsum(v["risk_share"] for v in rows), 1.0, abs_tol=1e-7)
    ):
        raise ValueError("波动贡献合计与账户不符")
    for a, b in combinations(sorted(x), 2):
        corr.append(
            {
                "left": titles.get(a, a),
                "right": titles.get(b, b),
                "corr": correlation(x[a], x[b]),
                "samples": len(bases),
            }
        )
    return {"rows": rows, "pairs": corr}


def _rows_at(items, key, dates):
    result = defaultdict(list)
    for item in items:
        if item[key] in dates:
            result[item[key]].append(item)
    return result


def _owners(positions, snapshots, strategies, mode, row):
    """Per-strategy closing quantities and net realized allocations, plus ledger checks."""
    changes = {k: 0.0 for k in strategies}
    by_symbol = defaultdict(dict)
    if not strategies:
        return changes, by_symbol
    if mode == "independent":
        for p in positions:
            if p.get("leg") not in changes:
                raise ValueError("独立策略的记账来源不明")
            changes[p["leg"]] += p["pnl"]
            if p["qty"] > 0:
                by_symbol[p["code"]][p["leg"]] = p["qty"]
    else:
        if mode != "shared" or len(snapshots) != 1:
            raise ValueError("共享账户缺少对应日期的分账记录")
        balances = snapshots[0]["balances"]
        if len(balances) != len(strategies) or {x["leg"] for x in balances} != set(strategies):
            raise ValueError("分账策略清单不符")
        for x in balances:
            changes[x["leg"]] = x["pnl"]
            for code, q in x["positions"].items():
                if q <= 0 or not isfinite(q):
                    raise ValueError("分账数量无效")
                by_symbol[code][x["leg"]] = q
        for field in ("cash", "equity", "receivable"):
            equal(fsum(x[field] for x in balances), row[field], "分账" + field)
        equal(fsum(x["market"] for x in balances), fsum(x["value"] for x in positions), "分账市值")
    counts = defaultdict(int)
    for p in positions:
        if p["qty"] > 0:
            counts[p["code"]] += p["qty"]
    if counts != {code: sum(q.values()) for code, q in by_symbol.items()}:
        raise ValueError("分账持仓与组合数量不符")
    equal(fsum(changes.values()), row["pnl"], "分账净损益")
    return changes, by_symbol


def _validate(row, items, opening):
    stamp = row["date"]
    if opening <= 0 or row["equity"] <= 0 or not isfinite(row["return"]):
        raise ValueError("净值或日收益无效")
    equal(opening + row["pnl"], row["equity"], "日初权益和损益")
    equal(opening * (1 + row["return"]), row["equity"], "日收益")
    if len(items) != len({(r.get("leg"), r["code"]) for r in items}):
        raise ValueError("同一账本持仓记录重复")
    seen = {}
    for p in items:
        if p["date"] != stamp or p["qty"] < 0 or p["value"] < 0 or p["price"] <= 0:
            raise ValueError("持仓计量或日期无效")
        equal(p["price"] * p["qty"], p["value"], "持仓市值")
        attrs = (p["price"], p["group"])
        if p["group"] not in POOL_NAMES or attrs != seen.setdefault(p["code"], attrs):
            raise ValueError("同一证券的分组或收盘估值不一致")
    equal(
        fsum(p["value"] for p in items) + row["cash"] + row["receivable"],
        row["equity"],
        "证券与资金",
    )
    equal(fsum(p["pnl"] for p in items), row["pnl"], "持仓净损益")
    if len({r["code"] for r in items if r["qty"]}) != row["holdings"]:
        raise ValueError("持仓数量与日结不符")


def analyze(rows, positions, sleeves, strategies, policy, opening, *, reference=None, targets=None):
    """One path for shared, independent, single and end-of-day paper accounts."""
    if not rows or [r["date"] for r in rows] != sorted({r["date"] for r in rows}):
        raise ValueError("风险窗口交易日异常")
    dates = {r["date"] for r in rows}
    positions_by_day = _rows_at(positions, "date", dates)
    sleeve_by_day = _rows_at(sleeves, "day", dates)
    n = len(rows)
    mode = policy.get("mode", "single")
    cap = policy.get("max_weight", 1.0) if mode == "shared" else None
    titles = {k: f"{v['title']} · {k[:5]}" for k, v in strategies.items()}
    groups = defaultdict(lambda: np.zeros(n))
    legs = {key: np.zeros(n) for key in titles}
    exposures = defaultdict(float)
    allocations = defaultdict(float)
    holdings = {}
    changes = []
    ranking = []
    bases = np.empty(n)
    for i, row in enumerate(rows):
        stamp = row["date"]
        items = positions_by_day[stamp]
        _validate(row, items, opening)
        bases[i] = opening
        end = row["equity"]
        amounts, owners = _owners(items, sleeve_by_day[stamp], strategies, mode, row)
        for name, value in amounts.items():
            legs[name][i] = value
        values = defaultdict(float)
        pnl = defaultdict(float)
        for p in items:
            group, code = p["group"], p["code"]
            groups[group][i] += p["pnl"]
            pnl[code] += p["pnl"]
            values[code] += p["value"]
            if i == n - 1 and p["qty"] > 0:
                exposures[group] += p["value"] / end
                if code not in holdings:
                    portions = owners.get(code, {})
                    for leg, q in portions.items():
                        allocations[leg] += q * p["price"] / end
                    holdings[code] = {
                        "code": code,
                        "group": group,
                        "price": p["price"],
                        "owners": [
                            {"name": titles[k], "qty": q, "weight": q * p["price"] / end}
                            for k, q in sorted(portions.items())
                        ],
                    }
        top = sorted(((v / end, code) for code, v in values.items() if v > 0), reverse=True)
        invested = fsum(w for w, _ in top)
        overlap = fsum(w for w, code in top if len(owners.get(code, {})) >= 2)
        hhi = fsum((w / invested) ** 2 for w, _ in top) if invested else 0
        changes.append(
            {
                "date": stamp,
                "invested": invested,
                "count": len(top),
                "top1": top[0][0] if top else 0.0,
                "top5": fsum(w for w, _ in top[:5]),
                "effective": 1 / hhi if hhi else None,
                "overlap": overlap,
                "over_cap": sum(w > cap + 1e-8 for w, _ in top) if cap is not None else None,
            }
        )
        if i == n - 1:
            for weight, code in top:
                h = holdings[code]
                h.update(
                    weight=weight,
                    value=values[code],
                    above_target_cap=cap is not None and weight > cap + 1e-8,
                    closing_target=targets.get(code, {}).get("weight", 0.0)
                    if targets is not None
                    else None,
                )
        negative = min(pnl, key=lambda c: (pnl[c], c), default=None)
        if negative and pnl[negative] >= -cash_noise(opening):
            negative = None
        ranking.append(
            {
                "date": stamp,
                "pnl": row["pnl"],
                "return": row["return"],
                "benchmark": reference[i] if reference is not None else None,
                "detractor": negative,
                "contribution": pnl.get(negative),
            }
        )
        opening = end
    returns = np.asarray([r["return"] for r in rows])
    worst = sorted(ranking, key=lambda r: (r["return"], r["date"]))[:5]
    return {
        "summary": _summary(rows, returns, reference),
        "pools": _group_table(groups, bases, returns, POOL_NAMES, exposures),
        "strategies": _group_table(legs, bases, returns, titles, allocations),
        "concentration": changes,
        "worst": worst,
        "cap": cap,
        "holdings": sorted(holdings.values(), key=lambda v: (-v["weight"], v["code"])),
        "mode": mode,
        "target_at_close": targets is not None,
        "over_cap_days": sum(bool(d["over_cap"]) for d in changes) if cap is not None else None,
    }


def backtest(report, version, until, length):
    if not report.get("daily") or report.get("version") != version:
        raise ValueError("回测版本不一致或没有日结数据")
    daily = report["daily"]
    start, stop = window([r["date"] for r in daily], until, length)
    opening = daily[start - 1]["equity"] if start else report["spec"]["capital"]
    rows = daily[start:stop]
    targets = next((r["targets"] for r in report.get("decisions", []) if r["date"] == until), None)
    data = analyze(
        rows,
        report["positions"],
        report.get("sleeves", []),
        report.get("strategies", {}),
        report.get("mix", {}),
        opening,
        reference=[r["benchmark"] for r in rows],
        targets=targets,
    )
    return {**data, "version": version, "reference": report["spec"]["benchmark"], "available": stop}


def paper(ident, revision, version, until, length):
    from quantminer import paper_report

    with paper_report.statement_book(ident, revision) as (conn, account, days):
        start, stop = window([str(d) for d in days], until, length)
        previous, opening, data = paper_report.read_period(conn, account, days, start, stop)
    if account["version"] != version:
        raise ValueError("结算版本已变化，请重新加载模拟账户")
    journals = [d["journal"] for d in data]
    rows = [j["day"] for j in journals]
    if any(
        str(x["trade_day"]) != r["date"] or x["account"] != ident
        for x, r in zip(data, rows, strict=True)
    ):
        raise ValueError("日结和账户记录不一致")
    symbol = account["spec"]["benchmark"]
    refs = paper_report.reference(data, symbol, previous)
    reference = [refs[r["date"]] for r in rows] if len(refs) == len(rows) else None
    positions = (p for j in journals for p in j["positions"])
    sleeves = (j["sleeves"] for j in journals if j.get("sleeves"))
    legs = account.get("legs") or {}
    result = analyze(
        rows,
        positions,
        sleeves,
        legs.get("strategies", {}),
        legs.get("mix", {}),
        opening,
        reference=reference,
        targets=journals[-1].get("targets"),
    )
    return {
        **result,
        "version": version,
        "revision": revision,
        "reference": symbol,
        "settlement_version": data[-1]["version"],
        "available": stop,
    }
