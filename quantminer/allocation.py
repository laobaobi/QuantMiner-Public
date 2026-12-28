"""Selection within each pool, then an independent budget across pools."""

import math

import numpy as np
import polars as pl

from quantminer.optimization import METHODS, bounded, covariance, posterior, solve


def risk_parity(returns):
    return solve("risk_parity", returns)["weights"]


def cap_allocation(raw, limit):
    return bounded(raw, limit)


def selected(pool, ranked, held):
    rows = ranked[: pool.count + pool.retain]
    keep = [r for r in rows if r[0] in held][: pool.count] if pool.retain else []
    rest = [r for r in rows if r not in keep]
    chosen = {r[0] for r in (keep + rest)[: pool.count]}
    return [r for r in rows if r[0] in chosen]


def due(spec, steps, day, previous):
    if steps == 0 or previous is None:
        return True
    if spec.period == "sessions":
        return steps % spec.rebalance == 0
    if spec.period == "week":
        return day.isocalendar()[:2] != previous.isocalendar()[:2]
    if spec.period == "month":
        return (day.year, day.month) != (previous.year, previous.month)
    return (day.year, (day.month - 1) // 3) != (previous.year, (previous.month - 1) // 3)


class History:
    """A narrow frame of warmed-up daily returns. Every call is bounded on the right."""

    def __init__(self, panel, window):
        self.window = window
        self.frame = panel.history
        if self.frame is None:
            self.frame = panel.frame.select("trade_date", "symbol", "ret")
        self.values = (
            panel.frame.select("trade_date", "symbol", "total_mv")
            if "total_mv" in panel.frame.columns
            else None
        )

    def __call__(self, names, day):
        recent = self.frame.filter((pl.col("trade_date") <= day) & pl.col("symbol").is_in(names))
        if recent["symbol"].n_unique() != len(names):
            raise ValueError("共同风险样本缺证券，不能填零")
        valid = (
            recent.pivot(on="symbol", index="trade_date", values="ret")
            .sort("trade_date")
            .select(names)
            .drop_nulls()
            .tail(self.window)
        )
        if valid.height < 5:
            raise ValueError("少于五个共同交易日，无法估计风险")
        return valid.to_numpy()

    def size(self, names, day):
        if self.values is None:
            raise ValueError("缺少估值依赖")
        current = self.values.filter((pl.col("trade_date") == day) & pl.col("symbol").is_in(names))
        values = dict(current.select("symbol", "total_mv").rows())
        if any(not values.get(x) or values[x] <= 0 for x in names):
            raise ValueError("所选证券缺有效市值，无法分配")
        return np.array([values[x] for x in names])


def _ratios(p, picks, risk, spec, day, history, details):
    names = [r[0] for r in picks]
    if p.weight in METHODS:
        risk_budget = (
            [p.allocations.get(k, 0) for k in names]
            if p.allocations and p.weight == "risk_parity"
            else None
        )
        if len(picks) == 1:
            return bounded([1.0], p.max_weight, p.require_full)
        solution = solve(
            p.weight,
            history(names, day),
            estimator=spec.covariance,
            risk=risk_budget,
            ceiling=p.max_weight,
            full=p.require_full,
        )
        details.update({k: v for k, v in solution.items() if k not in ("weights", "risk")})
        details["contribution"] = dict(zip(names, solution["risk"].tolist(), strict=True))
        return solution["weights"]
    if p.weight == "rank":
        raw = np.arange(len(picks), 0, -1)
    elif p.weight == "score":
        scores = np.array([r[1] for r in picks], dtype=float)
        raw = np.exp(scores - scores.max())
    elif p.weight == "market_cap":
        raw = history.size(names, day)
    elif p.weight == "manual":
        raw = [p.allocations.get(x, 0) for x in names]
        if sum(raw) <= 0:
            raise ValueError("入选证券未设置有效的手工权重")
    elif p.weight == "inverse_vol":
        raw = np.divide(1, risk, out=np.zeros_like(risk), where=risk > 0)
    else:
        raw = np.ones(len(picks))
    return bounded(raw, p.max_weight, p.require_full)


def allocate(spec, day, ranking, held, history, audit=None):
    groups = {}
    details = {}
    budgets = {k: p.budget for k, p in spec.pools.items() if p.budget}
    for key in budgets:
        p = spec.pools[key]
        picks = selected(p, ranking.get(key, []), held)
        info = {"method": p.weight, "requested": p.count, "selected": len(picks)}
        details[key] = info
        if not picks:
            if p.require_full:
                raise ValueError("满仓池没有入选证券 " + key)
            groups[key] = []
            continue
        risk = np.array([max(1e-5, r[2]) if r[2] and math.isfinite(r[2]) else 0.0 for r in picks])
        ratios = _ratios(p, picks, risk, spec, day, history, info)
        groups[key] = [(r[0], float(w), r[1]) for r, w in zip(picks, ratios, strict=True)]
        if spec.target_mode == "inverse_vol":
            if not np.all(risk > 0):
                raise ValueError("缺少波动率，不能动态配权")
            budgets[key] /= float(np.sqrt(np.sum((ratios * risk) ** 2))) or 1
    if spec.target_mode == "inverse_vol":
        active = [k for k in budgets if groups[k]]
        total = sum(budgets[k] for k in active)
        amount = sum(spec.pools[k].budget for k in active)
        for k in active:
            budgets[k] = amount * budgets[k] / total
    views = [
        v for v in spec.views if v.pool in budgets and v.start <= day <= v.end and v.confidence > 0
    ]
    if spec.target_mode == "views" and views:
        for v in views:
            budgets[v.pool] *= 1 + v.confidence * v.expected
        scale = max(1, sum(budgets.values()))
        budgets = {k: x / scale for k, x in budgets.items()}
    if spec.target_mode == "posterior" and views:
        pools = [k for k in sorted(groups) if groups[k]]
        opinions = [
            (pools.index(v.pool), v.expected, v.confidence) for v in views if v.pool in pools
        ]
        if opinions:
            names = [code for k in pools for code, _, _ in groups[k]]
            data = history(names, day)
            offset = 0
            samples = []
            for k in pools:
                w = np.array([r[1] for r in groups[k]])
                samples.append(data[:, offset : offset + len(w)] @ w)
                offset += len(w)
            posterior_w = posterior(
                np.stack(samples, axis=1),
                [budgets[k] for k in pools],
                opinions,
                estimator=spec.covariance,
            )
            budgets.update(dict(zip(pools, posterior_w.tolist(), strict=True)))
    targets = {}
    for group, items in groups.items():
        for code, ratio, score in items:
            if code in targets:
                raise ValueError("证券重复归属 " + code)
            targets[code] = {
                "weight": ratio * budgets[group] * spec.max_exposure,
                "pool": group,
                "score": score,
            }
    scale = 1.0
    if spec.vol_target and targets:
        names = sorted(targets)
        w = np.array([targets[k]["weight"] for k in names])
        cov = covariance(history(names, day), spec.covariance)
        vol = np.sqrt(w @ cov @ w * 242)
        scale = min(1.0, float(spec.vol_target / max(vol, 1e-9)))
        for item in targets.values():
            item["weight"] *= scale
    if audit is not None:
        audit.update(
            {
                "pools": details,
                "budget": budgets,
                "cash": 1 - sum(r["weight"] for r in targets.values()),
                "vol_scale": scale,
                "view_count": len(views),
                "method": spec.target_mode,
            }
        )
    return targets
