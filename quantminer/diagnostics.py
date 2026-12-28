"""Descriptive statistics only. Never feed a full-sample statistic back into a decision."""

from collections import defaultdict
from datetime import date
from decimal import Decimal

import numpy as np
import polars as pl

from quantminer.signals import DAY, clean, mean_std


def collinearity(matrix, keys, threshold=0.75):
    """PCA of rank correlations, VIF via residual variance and single-link grouping."""
    n = len(keys)
    matrix = np.asarray(matrix, dtype=float)
    good = np.isfinite(matrix.diagonal()) & (matrix.diagonal() > 1e-12)
    if not good.all() or not np.isfinite(matrix).all():
        return {
            "features": [
                {"name": k, "group": None, "vif": None, "status": "截面无变动或数据不足"}
                for k in keys
            ],
            "pca": [],
            "threshold": threshold,
        }
    matrix = np.clip((matrix + matrix.T) / 2, -1, 1)
    roots = list(range(n))
    for i in range(n):
        for j in range(i):
            if abs(matrix[i, j]) >= threshold:
                a, b = roots[i], roots[j]
                roots = [min(a, b) if v in (a, b) else v for v in roots]
    groups = {k: i + 1 for i, k in enumerate(sorted(set(roots)))}
    out = []
    for i in range(n):
        others = [k for k in range(n) if k != i]
        residual = 1.0
        if others:
            cors = matrix[i, others]
            residual -= cors @ np.linalg.pinv(matrix[np.ix_(others, others)], rcond=1e-10) @ cors
        vif = clean(1 / max(residual, 1e-12)) if residual > 1e-9 else None
        out.append(
            {
                "name": keys[i],
                "group": groups[roots[i]],
                "vif": vif,
                "status": "完全共线" if vif is None else ("高相关" if vif >= 5 else "可比较"),
            }
        )
    eigen, vectors = np.linalg.eigh(matrix)
    order = np.argsort(-eigen, kind="stable")
    components = []
    cum = 0.0
    for idx in order:
        row = vectors[:, idx]
        # Canonical orientation of loadings for stable replays.
        if row[np.argmax(abs(row))] < 0:
            row = -row
        ratio = max(0.0, eigen[idx]) / n
        cum += ratio
        components.append(
            {
                "variance": clean(ratio),
                "cumulative": clean(cum),
                "loadings": {k: clean(v) for k, v in zip(keys, row, strict=True)},
            }
        )
    return {"features": out, "pca": components, "threshold": threshold}


def increment(xy):
    """Partial Pearson correlation of ranks, using only complete pairs per date."""
    count, p = xy.shape
    result = [None] * (p - 1)
    if count <= p + 1:
        return result
    xy = xy - xy.mean(axis=0, keepdims=True)
    cov = xy.T @ xy
    for i in range(p - 1):
        others = [k for k in range(p - 1) if k != i]
        target = [i, p - 1]
        residual = cov[np.ix_(target, target)].copy()
        if others:
            left = cov[np.ix_(target, others)]
            residual -= left @ np.linalg.pinv(cov[np.ix_(others, others)], rcond=1e-10) @ left.T
        diag = residual.diagonal()
        if np.all(diag > 1e-9 * np.maximum(1, cov.diagonal()[target])):
            result[i] = clean(np.clip(residual[0, 1] / np.sqrt(diag.prod()), -1, 1))
    return result


def buckets(daily, prices):
    keys = sorted(prices)
    regimes = defaultdict(list)
    years = defaultdict(list)
    mapping = {}
    for i, day in enumerate(keys):
        if i >= 20 and prices[keys[i - 20]]:
            current = 100 * Decimal(str(prices[day]))
            prior = Decimal(str(prices[keys[i - 20]]))
            mapping[day] = (
                "上涨" if current > 103 * prior else ("下跌" if current < 97 * prior else "震荡")
            )
    for r in daily:
        day = date.fromisoformat(r["date"])
        years[day.year].append(r["rank_ic"])
        regimes[mapping.get(day, "未知")].append(r["rank_ic"])
    return {
        "years": {str(k): mean_std(v) for k, v in years.items()},
        "regimes": {k: mean_std(v) for k, v in regimes.items()},
    }


def extended(data, keys, names, assessment, prices):
    # A block of each security-day appears at most once in the explanatory matrix.
    corr = assessment["correlation"]
    matrix = [[corr[k][j] for j in keys] for k in keys]
    out = collinearity(matrix, keys)
    out.update(buckets(assessment["daily"], prices))
    group = {int(x["group"]): x["return"] for x in assessment["groups"]}
    out["spread"] = clean(group[5] - group[1]) if {1, 5} <= set(group) else None
    out["monotone"] = None
    if len(group) == 5:
        y = pl.Series([group[i] for i in range(1, 6)]).rank().to_numpy()
        if np.std(y) > 0:
            out["monotone"] = clean(np.corrcoef(np.arange(1, 6), y)[0, 1])
    out["note"] = (
        "聚类依据全期秩相关绝对值 ≥ 0.75 的连通分组。VIF 和 PCA 仅解释共线性，不参与历史打分。增量为控制其他因子后的日截面偏秩相关。"
    )
    paired = (
        data.filter(pl.col("forward").is_finite())
        .select(DAY, *[pl.col(k).rank().over(DAY).alias(k) for k in [*names, "forward"]])
        .sort(DAY)
    )
    values = [[] for _ in keys]
    for sub in paired.partition_by(DAY, include_key=False, maintain_order=True):
        partial = increment(sub.to_numpy())
        for dest, val in zip(values, partial, strict=True):
            dest.append(val)
    for i, k in enumerate(keys):
        stats = data[k]
        out["features"][i].update(
            {
                "partial": mean_std(values[i]),
                "count": stats.len(),
                "q05": clean(stats.quantile(0.05)),
                "median": clean(stats.median()),
                "q95": clean(stats.quantile(0.95)),
            }
        )
    return out
