"""Composition reuses the exact decisions of compatible, versioned runs."""

from datetime import date
from typing import Literal
from collections import defaultdict
import math
from pydantic import Field, model_validator
from quantminer.spec import Experiment, Strict, Pool, Costs
from quantminer.execution import Account
from quantminer.legs import Attribution, aggregate, strategy_sequence
from quantminer.budgets import adjust
from quantminer.research import inputs, BarIndex, uses_views, without_views, shadow_result
from quantminer.panel import load_panel
from quantminer.performance import breadth, report
from quantminer.runtime import digest
from quantminer.comparison import compare as compare


class Mix(Strict):
    title: str = Field("组合对照", min_length=1, max_length=80)
    weights: dict[str, float] = Field(min_length=2, max_length=8)
    capital: float = Field(1e6, ge=1000, le=1e11)
    costs: Costs = Field(default_factory=Costs)
    mode: Literal["shared", "independent"] = "shared"
    budget_method: Literal[
        "fixed",
        "risk_parity",
        "min_variance",
        "max_diversification",
        "mean_variance",
        "max_sharpe",
        "hrp",
        "cvar",
    ] = "fixed"
    covariance: Literal["sample", "shrink", "ewma"] = "shrink"
    window: int = Field(60, ge=20, le=252)
    every: int = Field(20, ge=1, le=252)
    anchor: float = Field(0.15, ge=0.01, le=0.9)
    max_weight: float = Field(1.0, gt=0, le=1)
    max_exposure: float = Field(1.0, gt=0, le=1)
    drawdown_stop: float | None = Field(None, gt=0, le=1)
    priority: list[str] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def check(self):
        if self.mode == "independent" and (
            self.budget_method != "fixed"
            or self.max_weight < 1
            or self.max_exposure < 1
            or self.drawdown_stop
        ):
            raise ValueError("独立账户采用固定初始资金，动态预算和合并后风险限制仅适用于共享资金")
        if self.priority and (
            len(self.priority) != len(self.weights) or set(self.priority) != set(self.weights)
        ):
            raise ValueError("优先级必须完整列出各策略且没有重复")
        total = math.fsum(self.weights.values())
        if any(x <= 0 for x in self.weights.values()) or not math.isclose(total, 1, abs_tol=1e-8):
            raise ValueError("策略预算须为正且合计 100%")
        # The sum tolerance admits decimal input rounding, never extra capital.
        if not math.isclose(total, 1, rel_tol=0, abs_tol=8 * math.ulp(1.0)):
            self.weights = {k: v / total for k, v in self.weights.items()}
        return self


def combine(mix, read_result, progress):
    progress(4, "读取策略决策快照")
    originals = {k: read_result(k) for k in mix.weights}
    sequence = strategy_sequence({k: r["spec"] for k, r in originals.items()}, mix.weights)
    runs = {k: originals[k] for k in sequence}
    baseline = {}
    incomplete = False
    changed = False
    for key, r in runs.items():
        spec = Experiment.model_validate(r["spec"])
        if not uses_views(spec):
            baseline[key] = r
            continue
        changed = True
        plain = r.get("shadow", {}).get("decisions")
        if plain is None:
            incomplete = True
            continue
        baseline[key] = {
            **r,
            "decisions": plain,
            "spec": without_views(spec).model_dump(mode="json"),
        }
    paired = changed and not incomplete
    result = _replay_mix(mix, runs, (lambda p, m: progress(4 + p // 2, m)) if paired else progress)
    if paired:
        pure = _replay_mix(
            mix, baseline, lambda p, m: progress(52 + int(p * 0.46), "纯量化对照 · " + m)
        )
        result["shadow"] = shadow_result(result, pure)
        result["notes"].append(
            "无观点组合以各自的历史信号重建目标，按同一资金规则分别计算预算、净额、风控和费用。"
        )
    elif incomplete:
        result["notes"].append("旧策略未保留无观点目标。请先重跑相关策略，再做组合级观点对照。")
    result["fingerprint"] = digest(result)
    return result


def _replay_mix(mix, runs, progress):
    samples = [Experiment.model_validate(r["spec"]) for r in runs.values()]
    base = samples[0]
    if any(
        (s.start, s.end, s.version, s.benchmark, s.validation_end, s.model != "rank")
        != (
            base.start,
            base.end,
            base.version,
            base.benchmark,
            base.validation_end,
            base.model != "rank",
        )
        for s in samples
    ):
        raise ValueError("需要相同区间、版本、基准和回放起点的实验")
    if any("decisions" not in r for r in runs.values()):
        raise ValueError("请选择有成交模拟的单策略实验")
    if any(
        [row["date"] for row in run["daily"]]
        != [row["date"] for row in next(iter(runs.values()))["daily"]]
        for run in runs.values()
    ):
        raise ValueError("组合交易日序列不一致")
    symbols = defaultdict(set)
    groups = {}
    by_strategy = {}
    for key, r in runs.items():
        by_strategy[key] = {date.fromisoformat(x["date"]): x["targets"] for x in r["decisions"]}
        for chosen in by_strategy[key].values():
            for code, it in chosen.items():
                symbols[it["pool"]].add(code)
                if code in groups and groups[code] != it["pool"]:
                    raise ValueError("子策略对证券分池不一致 " + code)
                groups[code] = it["pool"]
    if not groups:
        raise ValueError("所选策略没有目标持仓")
    pools = {
        k: Pool(symbols=sorted(s), declared=k != "stock", budget=1 / len(symbols))
        for k, s in symbols.items()
    }
    spec = Experiment(
        start=base.start,
        end=base.end,
        version=base.version,
        benchmark=base.benchmark,
        title=mix.title,
        pools=pools,
        capital=mix.capital,
        costs=mix.costs,
        drawdown_stop=mix.drawdown_stop,
        exclude_st=any(s.exclude_st for s in samples),
        confirmed_etf_status=any(s.confirmed_etf_status for s in samples),
    )
    panel = load_panel(spec)
    bars = BarIndex(panel, groups)
    events, windows = inputs(spec.version, spec, groups)
    days = [d for d in panel.days if str(d) >= runs[next(iter(runs))]["daily"][0]["date"]]
    if mix.mode == "shared":
        accounts = {"shared": Account(spec, groups)}
    else:
        accounts = {
            k: Account(spec.params(capital=mix.weights[k] * mix.capital), groups) for k in runs
        }
    split = Attribution(mix.capital, mix.weights, mix.priority, sequence=list(runs))
    journal = []
    budgets = []
    current = {}
    decisions = []
    for i, d in enumerate(days):
        if i % max(1, len(days) // 16) == 0:
            progress(15 + int(80 * i / len(days)), f"组合回放 {d}")
        needed = {k for a in accounts.values() for k in a.held() | a.pending.keys()}
        needed.update(k for seq in by_strategy.values() for k in seq.get(d, {}))
        needed.update(k for target in current.values() for k in target)
        todays = bars.on(d, needed)
        for acc in accounts.values():
            offset = len(acc.fills)
            acc.advance(d, todays, events.get(d, {}), windows.get(d, {}))
            if mix.mode == "shared":
                split.close_day(d, acc, events.get(d, {}), offset)
        budget = adjust(split, accounts["shared"], mix, i, d) if mix.mode == "shared" else None
        if budget:
            budgets.append(budget)
        changed = bool(budget)
        for key, seq in by_strategy.items():
            if d in seq:
                current[key] = seq[d]
                changed = True
                if mix.mode == "independent":
                    accounts[key].target(d, seq[d], todays)
        stopped = mix.mode == "shared" and accounts["shared"].stopped
        if changed or stopped:
            total_target = (
                {}
                if stopped
                else aggregate(
                    current, split.weights, ceiling=mix.max_weight, exposure=mix.max_exposure
                )
            )
            decisions.append({"date": str(d), "targets": total_target})
            if mix.mode == "shared":
                accounts["shared"].target(d, total_target, todays)
                split.plan(accounts["shared"], total_target)
        if mix.mode == "shared":
            journal.append(split.snapshot(accounts["shared"]))
    if mix.mode == "shared":
        combined = accounts["shared"]
    else:
        combined = Account(spec, groups)
        peak = prior = mix.capital
        for name, a in accounts.items():
            combined.fills.extend(dict(r, leg=name) for r in a.fills)
            combined.ledger.extend(dict(r, leg=name) for r in a.ledger)
            combined.entitlements.extend(dict(r, leg=name) for r in a.entitlements)
            combined.rejected.extend(dict(r, leg=name) for r in a.rejected)
            combined.notes.update(a.notes)
            combined.exceptions.extend(dict(r, leg=name) for r in a.exceptions)
        bydate = defaultdict(lambda: defaultdict(float))
        bases = defaultdict(lambda: defaultdict(float))
        values = defaultdict(set)
        for r in combined.ledger:
            bydate[r["date"]][r["code"]] += r["pnl"]
            bases[r["date"]][r["code"]] += r["basis"]
            if r["qty"] > 0:
                values[r["date"]].add(r["code"])
        for i, d in enumerate(days):
            rows = [a.daily[i] for a in accounts.values()]
            total = {
                k: sum(r[k] for r in rows)
                for k in ("cash", "equity", "pnl", "cumulative", "fees", "slippage", "receivable")
            }
            peak = max(peak, total["equity"])
            counts = breadth((pnl, bases[str(d)][code]) for code, pnl in bydate[str(d)].items())
            total.update(
                {
                    "date": str(d),
                    "return": total["pnl"] / prior,
                    "drawdown": total["equity"] / peak - 1,
                    "holdings": len(values[str(d)]),
                    "turnover": sum(r["turnover"] * (r["equity"] - r["pnl"]) for r in rows) / prior,
                    **counts,
                    "stopped": False,
                }
            )
            prior = total["equity"]
            combined.daily.append(total)
    # A synthetic combined Experiment has no training settings. Retain a
    # common evaluation boundary only when all source experiments agree.
    boundaries = {s.validation_end or s.train_end for s in samples}
    out = report(
        combined, panel.benchmark, spec, split=boundaries.pop() if len(boundaries) == 1 else None
    )
    out.update(
        {
            "mix": mix.model_dump(mode="json"),
            "spec": spec.model_dump(mode="json"),
            "version": spec.version,
            "decisions": decisions,
            "notes": sorted(combined.notes)
            + ["固定各实验目标路径，按组合账户资金和统一成本重新撮合。"],
            "engine": "vn.py Alpha 4.5.0",
            "evaluation": {},
            "universe": panel.counts,
        }
    )
    out["sleeves"] = journal
    out["budgets"] = budgets
    if mix.budget_method != "fixed":
        out["notes"].append(
            "跨策略预算基于已结算损益除以前一日分配权益，按设定比例锚定初始预算。仅重配未来目标，虚拟分账不划入外部资金。"
        )
    out["strategies"] = {k: v["spec"] for k, v in runs.items()}
    if journal:
        out["notes"].append(
            "共享资金按策略归属划分持仓。策略间按信号收盘价内部划转，不计费；策略现金可为负，代表占用其他策略闲置现金，组合总现金不得透支。"
        )
        if not math.isclose(
            sum(r["fees"] for r in journal[-1]["balances"]),
            sum(t["fees"] for t in combined.fills),
            abs_tol=1e-5,
        ):
            raise AssertionError("累计策略费用核对失败")
    return out
