"""Compact, aligned comparisons of immutable post-cost reports."""

from math import fsum, isclose, isfinite


def _decisions(report, timeline):
    targets = {}
    for d in report.get("decisions", ()):
        stamp = d["date"]
        if stamp in targets or stamp not in timeline:
            raise ValueError("实验调仓日重复或不在交易日内")
        weights = {}
        for symbol, position in d["targets"].items():
            weight = position["weight"]
            if not isfinite(weight) or weight < 0:
                raise ValueError("实验含无效目标比例")
            if weight > 1e-12:
                weights[symbol] = (weight, position["pool"])
        if fsum(v[0] for v in weights.values()) > 1 + 1e-7:
            raise ValueError("目标总权重超出资金上限")
        targets[stamp] = weights
    return targets


def _compact(codes):
    keys = sorted(codes)
    return ", ".join(keys[:10]) + (f" 等 {len(keys)} 只" if len(keys) > 10 else "")


def differences(left, right):
    """Compare the last active target on the union of signal dates, including cash."""
    a, b = {}, {}
    rows = []
    changes = 0
    for day in sorted(left.keys() | right.keys()):
        a, b = left.get(day, a), right.get(day, b)
        old, new = a.keys() - b.keys(), b.keys() - a.keys()
        changes += bool(old or new)
        codes = sorted(a.keys() | b.keys())
        delta = {c: b.get(c, (0,))[0] - a.get(c, (0,))[0] for c in codes}
        cash = -fsum(delta.values()) or 0.0
        distance = (fsum(map(abs, delta.values())) + abs(cash)) / 2
        if not (old or new) and distance <= 1e-10:
            continue
        pools = sorted(
            {
                value[1]
                for c in codes
                if abs(delta[c]) > 1e-12
                for value in (a.get(c), b.get(c))
                if value
            }
        )
        top = max(codes, key=lambda c: abs(delta[c]))
        rows.append(
            {
                "day": day,
                "left_signal": day in left,
                "right_signal": day in right,
                "from_size": len(a),
                "to_size": len(b),
                "added": _compact(new),
                "removed": _compact(old),
                "added_count": len(new),
                "removed_count": len(old),
                "pools": ", ".join(pools),
                "max_code": top,
                "before": a.get(top, (0,))[0],
                "after": b.get(top, (0,))[0],
                "cash_change": cash,
                "distance": distance,
            }
        )
    return {
        "days": len(left.keys() | right.keys()),
        "names_changed": changes,
        "weights_only": len(rows) - changes,
        "items": rows,
    }


def fund_basis(r):
    specs = r.get("strategies") or {"single": r["spec"]}
    methods = {
        s.get("fund_signal", "unit")
        for s in specs.values()
        if any(k != "stock" and p.get("budget") for k, p in s.get("pools", {}).items())
    }
    return next(iter(methods)) if len(methods) == 1 else "mixed" if methods else None


def _metrics(r):
    s = r["summary"]
    capital = r["spec"]["capital"]
    if not capital or not isfinite(capital) or capital < 0:
        raise ValueError("对照实验的初始资金无效")
    a = r["attribution"]
    contributions = {k: v / capital for k, v in {**a["gross_by_pool"], "cost": a["cost"]}.items()}
    return (s["start"], s["end"], r["spec"]["benchmark"], r["version"]), contributions


def compare(results):
    """Consume one full report at a time. Do not return all ledger rows to chart clients."""
    from quantminer.risk_review import correlation

    out = []
    daily_returns = []
    comparisons = []
    basis = days = first = initial = first_cost = first_targets = timeline = first_return = None
    for report in results:
        if not report.get("daily") or "attribution" not in report:
            raise ValueError("只能比较带有净值的回测")
        observed, contributions = _metrics(report)
        dates = [d["date"] for d in report["daily"]]
        summary = report["summary"]
        if not out:
            basis, days, first = observed, dates, contributions
            initial, first_cost, first_return = (
                report["spec"]["capital"],
                summary["cost"],
                summary["return"],
            )
            timeline = set(days)
            if days != sorted(timeline) or (days[0], days[-1]) != basis[:2]:
                raise ValueError("基线交易日顺序或首尾不一致")
        elif observed != basis or dates != days:
            raise ValueError("对照须采用相同版本、基准和完整交易日序列")
        targets = _decisions(report, timeline)
        if not out:
            first_targets = targets
        delta = {
            k: contributions.get(k, 0) - first.get(k, 0)
            for k in sorted(contributions.keys() | first.keys())
        }
        delta["unexplained"] = summary["return"] - first_return - fsum(delta.values())
        capital = report["spec"]["capital"]
        out.append(
            {
                "title": report["spec"]["title"],
                "summary": summary,
                "regimes": report["regimes"],
                "sensitivity": report.get("sensitivity", {}),
                "difference": delta,
                "curve": [d["net"] for d in report["daily"]],
                "basis": fund_basis(report),
                "capital": capital,
                "extra_cost": summary["cost"] - first_cost
                if isclose(initial, capital, abs_tol=1e-8, rel_tol=0)
                else None,
                "cost_rate_change": summary["cost"] / capital - first_cost / initial,
                "target_diff": differences(first_targets, targets) if out else None,
            }
        )
        rates = [r["return"] for r in report["daily"]]
        if not all(isfinite(x) for x in rates):
            raise ValueError("日收益序列包含非有限数值")
        for i, other in enumerate(daily_returns):
            comparisons.append(
                {
                    "left": f"{i + 1} · {out[i]['title']}",
                    "right": f"{len(out)} · {out[-1]['title']}",
                    "days": len(rates),
                    "corr": correlation(other, rates),
                }
            )
        daily_returns.append(rates)
        del report
    if not out:
        raise ValueError("请选择实验")
    out[0]["dates"] = days
    out[0]["correlations"] = comparisons
    return out
