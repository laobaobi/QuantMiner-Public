"""The same return matrix API is used for securities and for strategy budgets."""

import numpy as np
from scipy.optimize import linprog, minimize

METHODS = {
    "risk_parity",
    "min_variance",
    "max_diversification",
    "mean_variance",
    "max_sharpe",
    "hrp",
    "cvar",
}
NAMES = {
    "risk_parity": "风险平价",
    "min_variance": "最小方差",
    "max_diversification": "最大分散化",
    "mean_variance": "均值方差",
    "max_sharpe": "最大夏普",
    "hrp": "分层风险平价",
    "cvar": "最小 CVaR",
}


def covariance(returns, method="shrink"):
    data = np.asarray(returns, dtype=float)
    if data.ndim != 2 or len(data) < 5 or data.shape[1] < 1 or not np.isfinite(data).all():
        raise ValueError("协方差要求至少 5 个共同交易日及有限收益矩阵")
    if method == "shrink":
        from sklearn.covariance import LedoitWolf

        cov = LedoitWolf().fit(data).covariance_
    elif method == "sample":
        cov = np.atleast_2d(np.cov(data, rowvar=False))
    elif method == "ewma":
        decay = 0.94 ** np.arange(len(data) - 1, -1, -1)
        cov = np.atleast_2d(np.cov(data, rowvar=False, aweights=decay))
    else:
        raise ValueError("未知协方差估计")
    if not np.all(np.isfinite(cov)) or np.any(np.diag(cov) < 1e-16):
        raise ValueError("存在恒定收益，无法估计风险")
    return (cov + cov.T) / 2 + np.eye(cov.shape[0]) * 1e-12


def bounded(raw, ceiling=1.0, full=False):
    w = np.asarray(raw, dtype=float)
    if w.ndim != 1 or not np.isfinite(w).all() or np.any(w < 0) or not 0 < ceiling <= 1:
        raise ValueError("证券预算必须为有效的非负数，仓位上限须在 0 与 1 之间")
    out = np.zeros_like(w)
    free = w > 0
    if full and ceiling * free.sum() < 1 - 1e-10:
        raise ValueError("满仓约束不可行，候选数量与仓位上限不足以覆盖 100%")
    while free.any() and out.sum() < 1 - 1e-12:
        active = w * free
        weights = active / active.sum() * (1 - out.sum())
        hit = free & (weights > ceiling)
        if not hit.any():
            out[free] = weights[free]
            break
        out[hit] = ceiling
        free[hit] = False
    return out


def hrp(cov):
    """Recursive bisection in single-linkage order with inverse-variance clusters."""
    from scipy.cluster.hierarchy import leaves_list, linkage
    from scipy.spatial.distance import squareform

    std = np.sqrt(np.diag(cov))
    corr = np.clip(cov / np.outer(std, std), -1, 1)
    distances = np.sqrt(np.maximum(0, (1 - corr) * 0.5))
    order = leaves_list(linkage(squareform(distances, checks=False), method="single"))
    weights = np.ones(len(order))

    def variance(indices):
        matrix = cov[np.ix_(indices, indices)]
        w = 1 / np.diag(matrix)
        w /= w.sum()
        return w @ matrix @ w

    def divide(cluster):
        if len(cluster) < 2:
            return
        left, right = np.array_split(cluster, 2)
        a, b = variance(left), variance(right)
        weights[left] *= b / (a + b)
        weights[right] *= a / (a + b)
        divide(left)
        divide(right)

    divide(order)
    return weights


def solve(method, returns, *, estimator="shrink", risk=None, ceiling=1.0, full=False):
    x = np.asarray(returns, dtype=float)
    if method not in METHODS or x.ndim != 2 or x.shape[1] > 80:
        raise ValueError("优化仅支持指定算法且最多 80 项")
    n = x.shape[1]
    cov = covariance(x, estimator)
    if full and n * ceiling < 1 - 1e-10:
        raise ValueError("指定单项上限不支持满仓")
    cap = max(1 / n, ceiling)
    annual = cov * 242
    means = x.mean(axis=0) * 242
    std = np.sqrt(np.diag(cov))
    initial = bounded(1 / std, cap)
    if n == 1:
        raw = np.ones(1)
    elif method == "hrp":
        raw = hrp(cov)
    elif method == "cvar":
        # Minimize the empirical loss tail with an independent VaR variable.
        t = len(x)
        if t < 20:
            raise ValueError("最小 CVaR 需要至少 20 个共同交易日")
        c = np.r_[np.zeros(n), 1.0, np.full(t, 1 / (0.05 * t))]
        constraints = np.c_[-x, -np.ones(t), -np.eye(t)]
        result = linprog(
            c,
            A_ub=constraints,
            b_ub=np.zeros(t),
            A_eq=np.r_[np.ones(n), np.zeros(1 + t)][None, :],
            b_eq=[1.0],
            bounds=[(0, cap)] * n + [(None, None)] + [(0, None)] * t,
            method="highs",
        )
        if not result.success:
            raise ValueError("最小 CVaR 未找到可行解")
        raw = result.x[:n]
    else:
        target = np.ones(n) / n if risk is None else np.asarray(risk, dtype=float)
        if (
            target.shape != (n,)
            or np.any(target < 0)
            or not np.isfinite(target).all()
            or target.sum() <= 0
        ):
            raise ValueError("风险预算无效")
        target = target / target.sum()

        def loss(w):
            variance = max(w @ annual @ w, 1e-14)
            if method == "risk_parity":
                contribution = w * (annual @ w) / variance
                return np.square(contribution - target).sum()
            if method == "min_variance":
                return variance
            if method == "max_diversification":
                return -np.sqrt(242) * (w @ std) / np.sqrt(variance)
            if method == "max_sharpe":
                return -(w @ means) / np.sqrt(variance)
            if method == "mean_variance":
                return 2.5 * variance - w @ means
            raise ValueError("未知算法")

        result = minimize(
            loss,
            initial,
            method="SLSQP",
            bounds=[(0, cap)] * n,
            constraints=[{"type": "eq", "fun": lambda w: w.sum() - 1}],
            options={"ftol": 1e-11, "maxiter": 350},
        )
        if not result.success:
            raise ValueError(NAMES[method] + " 未收敛，无法提交无效权重")
        raw = result.x
    if not np.isfinite(raw).all() or abs(raw.sum() - 1) > 1e-6 or raw.min() < -1e-6:
        raise ValueError("优化解违反非负和总和约束")
    w = bounded(np.maximum(0, raw), ceiling, full)
    var = w @ annual @ w
    return {
        "weights": w,
        "annual_vol": float(np.sqrt(var)),
        "risk": w * (annual @ w) / max(var, 1e-14),
        "samples": len(x),
        "cash": float(1 - w.sum()),
        "method": method,
        "estimator": estimator,
        "status": "已计算" if w.sum() > 1 - 1e-9 else "仓位上限导致留现金",
    }


def posterior(returns, prior, views, *, risk_price=3.0, tau=0.05, estimator="shrink"):
    """Long-only Black-Litterman with absolute, annual excess-return views.

    The prior is the user's allocation. Cash is allowed. Probabilities, raw ranks
    and expected returns must never be implicitly interchanged.
    """
    prior = np.asarray(prior, dtype=float)
    if np.any(prior < 0) or prior.sum() > 1 + 1e-9 or not np.isfinite(prior).all():
        raise ValueError("观点融合基准无效")
    active = [(i, q, c) for i, q, c in views if c > 0]
    if not active:
        return prior.copy()
    cov = covariance(returns, estimator) * 242
    if len(cov) != len(prior):
        raise ValueError("观点与资产数量不一致")
    budget = prior.sum()
    base = risk_price * (cov @ prior)
    p = np.eye(len(prior))[[i for i, _, _ in active]]
    q = np.array([val for _, val, _ in active])
    confidence = np.array([c for _, _, c in active])
    if np.any(confidence > 1) or not np.isfinite(q).all():
        raise ValueError("观点置信度或预期收益无效")
    uncertainty = tau * cov
    v = p @ uncertainty @ p.T
    noise = np.diag(np.maximum(1e-10, np.diag(v) * (1 - confidence) / confidence))
    forecast = base + uncertainty @ p.T @ np.linalg.solve(v + noise, q - p @ base)

    def loss(w):
        return 0.5 * risk_price * (w @ cov @ w) - forecast @ w

    result = minimize(
        loss,
        prior,
        method="SLSQP",
        bounds=[(0, budget)] * len(prior),
        constraints=[{"type": "ineq", "fun": lambda w: budget - w.sum()}],
        options={"ftol": 1e-12, "maxiter": 250},
    )
    if not result.success or result.x.sum() > budget + 1e-8:
        raise ValueError("观点融合的非负约束优化不可行")
    return np.maximum(0, result.x)
