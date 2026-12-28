"""Attribute one vn.py simulation to strategy sleeves; never duplicate market orders."""

from collections import defaultdict
import math
from quantminer import dividends, fund_terms
from quantminer.execution import lot
from quantminer.runtime import digest


def strategy_sequence(strategies, weights):
    """Stable solver columns and lot tie breaks, based only on declared information.

    A task UUID identifies a run. It must never choose between different strategies.
    Exactly interchangeable copies fall back to their IDs only for bookkeeping.
    """
    if strategies.keys() != weights.keys():
        raise ValueError("策略配置与资金预算不一致")

    def identity(name):
        spec = strategies[name]
        inputs = {
            k: v
            for k, v in spec.items()
            if k not in ("title", "end", "version", "full_report", "sensitivity")
        }
        inputs["views"] = [
            {k: v for k, v in view.items() if k not in ("note", "reference")}
            for view in inputs.get("views", [])
        ]
        return digest(inputs), -weights[name], spec.get("title", ""), name

    return sorted(strategies, key=identity)


def distribute(total, demands, order=(), step=1, *, rank=None):
    """Integer largest remainder, or explicit priority. Never exceed a request."""
    if total < 0 or total > sum(demands.values()) or any(n < 0 for n in demands.values()):
        raise ValueError("部分成交分配超过需求")
    ans = {k: 0 for k in demands}
    if not total:
        return ans
    if order:
        left = total
        for k in [*order, *sorted(demands.keys() - set(order))]:
            if k in demands:
                ans[k] = min(left, demands[k])
                left -= ans[k]
        return ans
    size = sum(demands.values())
    quotas = {k: total * v / size for k, v in demands.items()}
    ans = {k: min(demands[k], int(q // step) * step) for k, q in quotas.items()}
    left = total - sum(ans.values())
    for k in sorted(demands, key=lambda k: (ans[k] - quotas[k], rank[k] if rank else k)):
        n = min(demands[k] - ans[k], left, step)
        ans[k] += n
        left -= n
    assert not left
    return ans


def split_positions(total, weights, step=1, *, rank=None):
    """Position quotas are unbounded. Book odd shares only when there is an aggregate odd lot."""
    result = {k: 0 for k in weights}
    if not total:
        return result
    positive = {k: v for k, v in weights.items() if v > 0}
    if not positive:
        raise ValueError("持仓分配缺少权重")
    den = math.fsum(positive.values())
    quotas = {k: total * v / den for k, v in positive.items()}
    for k, q in quotas.items():
        result[k] = int(q // step) * step
    left = total - sum(result.values())
    for k in sorted(positive, key=lambda k: (result[k] - quotas[k], rank[k] if rank else k)):
        result[k] += min(step, left)
        left -= min(step, left)
    assert not left
    return result


def aggregate(current, weights, *, ceiling=1.0, exposure=1.0):
    result = {}
    for key, selection in sorted(current.items()):
        for code, t in selection.items():
            item = result.setdefault(code, {"weight": 0.0, "pool": t["pool"], "legs": {}})
            if item["pool"] != t["pool"]:
                raise ValueError("策略间资产池冲突 " + code)
            weight = t["weight"] * weights[key]
            item["legs"][key] = weight
    for item in result.values():
        old = item["weight"] = math.fsum(item["legs"].values())
        if old > 0 and (ceiling < old or exposure < 1):
            new = min(ceiling, old * exposure)
            item["legs"] = {k: v * new / old for k, v in item["legs"].items()}
            item["weight"] = new
    return result


class Attribution:
    """Tracks virtual shares, cash and dividends at the aggregate account's exact fill prices."""

    def __init__(self, capital, weights, order=(), state=None, *, sequence=None):
        self.order = order
        self.sequence = list(sequence) if sequence is not None else sorted(weights)
        self.rank = {name: i for i, name in enumerate(self.sequence)}
        if len(self.sequence) != len(weights) or self.rank.keys() != weights.keys():
            raise ValueError("策略顺序与预算不匹配")
        self.weights = weights
        self.state = state or {
            "books": {
                k: {
                    "cash": capital * w,
                    "initial": capital * w,
                    "peak": capital * w,
                    "qty": {},
                    "due": [],
                    "fees": 0.0,
                    "equity": capital * w,
                }
                for k, w in weights.items()
            },
            "external": {},
        }
        previous = self.state.get("sequence")
        if previous is None and self.state.get("budget", {}).get("recent"):
            # Prior books appended each return vector in lexical task-ID order.
            previous = sorted(weights)
        if previous is not None and list(previous) != self.sequence:
            raise ValueError("策略预算列顺序与账本不符，未推进结算")
        self.state["sequence"] = self.sequence.copy()
        self.books = self.state["books"]
        if self.books.keys() != weights.keys():
            raise ValueError("子策略发生变化")
        self.events = []

    def positions(self, code):
        return {k: b["qty"].get(code, 0) for k, b in self.books.items()}

    def close_day(self, day, acc, events, fill_start):
        """Reconcile entitlements and net fills before planning the next close's targets."""
        self.events = []
        fills = {f["code"]: f for f in acc.fills[fill_start:]}
        for code in sorted(set().union(*(b["qty"] for b in self.books.values()))):
            prev = self.positions(code)
            if not sum(prev.values()):
                continue
            actions = events.get(code, [])
            after = acc.qty(code) - fills.get(code, {}).get("qty", 0)
            positions = prev
            if after != sum(prev.values()):
                if not actions:
                    raise AssertionError("无权益事件的股数变化 " + code)
                positions = split_positions(after, prev, rank=self.rank)
                for k, q in positions.items():
                    self.books[k]["qty"][code] = q
            if actions:
                # The register rounds once for the whole account, never once per strategy.
                basis = positions if fund_terms.after_split(day, code, actions) else prev
                for action in actions:
                    if action.get("cash_dividend"):
                        for key, q in basis.items():
                            if q:
                                self.books[key]["due"].append(dividends.claim(day, code, q, action))
        for b in self.books.values():
            b["due"], paid = dividends.settle(b["due"], day)
            for item in paid:
                b["cash"] += item["amount"]
        for code, f in fills.items():
            sign = 1 if f["qty"] > 0 else -1
            demand = {
                k: abs(v) for k, v in self.state["external"].get(code, {}).items() if v * sign > 0
            }
            if not demand and sign < 0:
                demand = self.positions(code)
            allocations = distribute(
                abs(f["qty"]), demand, self.order, lot(code, acc.groups[code])[1], rank=self.rank
            )
            entries = []
            for key, qty in allocations.items():
                if not qty:
                    continue
                b = self.books[key]
                fee = f["fees"] * qty / abs(f["qty"])
                b["qty"][code] = b["qty"].get(code, 0) + sign * qty
                b["cash"] -= sign * qty * f["price"] + fee
                b["fees"] += fee
                entries.append({"leg": key, "qty": sign * qty, "fees": fee})
            if sum(x["qty"] for x in entries) != f["qty"] or not math.isclose(
                sum(x["fees"] for x in entries), f["fees"], abs_tol=1e-7
            ):
                raise AssertionError("成交与费用拆分失败")
            self.events.append(
                {"kind": "market", "code": code, "price": f["price"], "allocations": entries}
            )
        self.state["external"] = {}

    def plan(self, acc, targets):
        """Cross internal differences at the signal close. Only the residual goes to vn.py."""
        for code in sorted(acc.held() | acc.pending.keys() | targets.keys()):
            if code in acc.retired:
                continue  # No internal crossing at a stale pre-delisting price.
            current = self.positions(code)
            delta = acc.pending.get(code, {}).get("delta", 0)
            qty = acc.qty(code) + delta
            goal = targets.get(code, {}).get("legs", {})
            if qty > 0 and not sum(goal.values()):
                goal = current
            desired = split_positions(qty, goal, lot(code, acc.groups[code])[1], rank=self.rank)
            diff = {k: desired.get(k, 0) - q for k, q in current.items()}
            buys = {k: v for k, v in diff.items() if v > 0}
            sells = {k: -v for k, v in diff.items() if v < 0}
            cross = min(sum(buys.values()), sum(sells.values()))
            if cross:
                receipt = []
                for needs, sign in [(buys, 1), (sells, -1)]:
                    for k, n in distribute(cross, needs, self.order, rank=self.rank).items():
                        if n:
                            self.books[k]["qty"][code] = current[k] + sign * n
                            self.books[k]["cash"] -= sign * n * acc.last[code]
                            diff[k] -= sign * n
                            receipt.append({"leg": k, "qty": sign * n, "fees": 0.0})
                self.events.append(
                    {
                        "kind": "internal",
                        "code": code,
                        "price": acc.last[code],
                        "quantity": cross,
                        "allocations": receipt,
                    }
                )
            if sum(diff.values()) != delta or sum(abs(q) for q in diff.values()) != abs(delta):
                raise AssertionError("内部抵消与净委托不符")
            if delta:
                self.state["external"][code] = {k: q for k, q in diff.items() if q}

    def snapshot(self, acc):
        rows = []
        combined = defaultdict(int)
        for key in self.sequence:
            b = self.books[key]
            b["qty"] = {c: q for c, q in b["qty"].items() if q}
            for c, q in b["qty"].items():
                if q < 0:
                    raise AssertionError("子策略卖空")
                combined[c] += q
            credit = sum(x["amount"] for x in b["due"])
            market = sum(q * acc.last[c] for c, q in sorted(b["qty"].items()))
            equity = b["cash"] + market + credit
            before = b["equity"]
            b["peak"] = max(b["peak"], equity)
            b["equity"] = equity
            rows.append(
                {
                    "leg": key,
                    "equity": equity,
                    "pnl": equity - before,
                    "cumulative": equity - b["initial"],
                    "fees": b["fees"],
                    "cash": b["cash"],
                    "market": market,
                    "receivable": credit,
                    "positions": b["qty"].copy(),
                    "drawdown": equity / b["peak"] - 1,
                    "budget": self.weights[key],
                }
            )
        if dict(combined) != {c: acc.qty(c) for c in acc.held()}:
            raise AssertionError("各策略与组合持仓不符")
        for key, expected in [
            ("cash", acc.cash),
            ("equity", acc.equity()),
            ("receivable", sum(x["amount"] for x in acc.receivables)),
        ]:
            if not math.isclose(
                sum(row[key] for row in rows), expected, abs_tol=1e-5, rel_tol=1e-10
            ):
                raise AssertionError("子策略与组合账本不符 " + key)
        return {"day": acc.daily[-1]["date"], "balances": rows, "events": list(self.events)}
