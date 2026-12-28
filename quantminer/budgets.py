"""Self-financing strategy budgets from the same post-cost paper or backtest ledger."""

import numpy as np

from quantminer.optimization import solve


def adjust(split, account, policy, step, day):
    """Read today's settled PnL, then set a target for a subsequent execution only."""
    state = split.state.setdefault("budget", {"weights": policy.weights.copy(), "recent": []})
    keys = split.sequence
    if state["weights"].keys() != split.rank.keys():
        raise ValueError("滚动收益列与预算不一致")
    split.weights = state["weights"]
    if policy.budget_method == "fixed" or step == 0:
        return None
    books = split.books
    before = sum(books[k]["equity"] for k in keys)
    if before <= 0:
        raise ValueError("组合权益无效，不能继续估计预算")
    obs = []
    for k in keys:
        b = books[k]
        nav = (
            b["cash"]
            + sum(t["amount"] for t in b["due"])
            + sum(b["qty"][s] * account.last[s] for s in sorted(b["qty"]))
        )
        capital = before * split.weights[k]
        if capital <= 1e-9:
            raise ValueError("策略预算过小")
        obs.append((nav - b["equity"]) / capital)
    state["recent"].append([str(day), *obs])
    state["recent"] = state["recent"][-policy.window :]
    if step % policy.every or len(state["recent"]) < policy.window:
        return None
    returns = np.asarray([r[1:] for r in state["recent"]])
    info = {
        "date": str(day),
        "from": state["recent"][0][0],
        "samples": len(returns),
        "method": policy.budget_method,
        "estimator": policy.covariance,
    }
    if not np.any(np.std(returns, axis=0) > 1e-9):
        info.update(status="共同收益无变化，保留现行预算", weights=split.weights.copy())
        return info
    opt = solve(
        policy.budget_method,
        returns,
        estimator=policy.covariance,
        risk=[policy.weights[k] for k in keys] if policy.budget_method == "risk_parity" else None,
    )
    # Preserve a declared share of the original budget. Otherwise a zero-weight
    # strategy would generate no observations and could never re-enter.
    updated = opt["weights"] * (1 - policy.anchor) + policy.anchor * np.array(
        [policy.weights[k] for k in keys]
    )
    state["weights"] = dict(zip(keys, updated.tolist(), strict=True))
    split.weights = state["weights"]
    info.update(
        status="已估计",
        weights=split.weights.copy(),
        raw=dict(zip(keys, opt["weights"].tolist(), strict=True)),
        risk=dict(zip(keys, opt["risk"].tolist(), strict=True)),
    )
    return info
