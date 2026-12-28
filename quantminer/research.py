"""Script, queue, workbench and paper accounts all use this research pipeline."""

from collections import defaultdict
from datetime import date, time
import polars as pl

from quantminer.allocation import allocate, History
from quantminer.observations import schedule as decision_schedule
from quantminer.execution import Account
from quantminer.factors import requested
from quantminer.panel import load_panel
from quantminer.performance import report
from quantminer.runtime import digest
from quantminer.signals import evaluate
from quantminer.spec import Experiment
from quantminer.versions import reader, manifest


class BarIndex:
    """Keep native columns and materialize only requested marks (one pass per session)."""

    def __init__(self, panel, selected, begin=None):
        from itertools import accumulate

        # A paper replay may start after the last bar. Preserve lifecycle
        # evidence separately and reveal it only when its effective date arrives.
        selected = sorted(selected)
        dates = (
            panel.frame.select("symbol", "delist_date")
            .drop_nulls()
            .filter(pl.col("symbol").is_in(selected))
            .unique()
        )
        self.retirements = dict(dates.iter_rows())
        if len(self.retirements) != dates.height:
            raise ValueError("同一证券存在冲突的退市日期")
        source = panel.frame if begin is None else panel.frame.filter(pl.col("trade_date") >= begin)
        self.frame = source.select(
            "symbol",
            "trade_date",
            "open",
            "high",
            "low",
            "close",
            "pre_close",
            "volume",
            "amount",
            "status",
            "risk_warning",
            "is_trading",
            "factor",
        ).filter(pl.col("symbol").is_in(selected))
        # Panel is ordered by (symbol, trade_date). Keep both partition boundaries
        # and integer session keys, not millions of Python dictionaries.
        counts = self.frame["symbol"].rle().struct.unnest()
        lengths = counts["len"].to_list()
        ends = list(accumulate(lengths))
        self.locations = {
            name: (end - n, end)
            for name, n, end in zip(counts["value"], lengths, ends, strict=True)
        }
        if len(self.locations) != len(lengths):
            raise ValueError("行情分组不连续")
        self.dates = self.frame["trade_date"].cast(pl.Int32).to_numpy()
        self.fields = self.frame.columns[2:]
        self.epoch = date(1970, 1, 1)

    def on(self, d, names):
        lookup = (d - self.epoch).days
        found = {}
        for code in sorted(names):
            end_date = self.retirements.get(code)
            if end_date and d >= end_date:
                found[code] = {"delist_date": end_date, "status": "delisted", "is_trading": False}
                continue
            pair = self.locations.get(code)
            if pair is None:
                continue
            start, end = pair
            i = start + int(self.dates[start:end].searchsorted(lookup))
            if i < end and self.dates[i] == lookup:
                found[code] = dict(zip(self.fields, self.frame.row(i)[2:], strict=True))
        return found


def inputs(version, spec, selected, claim_codes=()):
    events = defaultdict(lambda: defaultdict(list))
    windows = defaultdict(dict)
    actions = set(selected).union(claim_codes)
    minute = bool(selected) and spec.costs.execution in ("twap", "window_vwap")
    if not actions:
        return events, windows
    from quantminer.partitions import Window

    bounds = Window(spec.start, spec.end, tuple(sorted(actions)) if len(actions) <= 120 else ())
    from quantminer.fund_terms import align_conversions

    with reader(
        version,
        ["corporate_actions", "trading_calendar"] + (["minute_bars_5m"] if minute else []),
        window=bounds,
    ) as db:
        calendar = [
            r[0]
            for r in db.execute(
                "select trade_date from trading_calendar where is_trading and trade_date<=? order by 1",
                [spec.end],
            ).fetchall()
        ]
        sessions = [d for d in calendar if d >= spec.start]
        prior = max((d for d in calendar if d < spec.start), default=None)
        records = db.sql(
            """select * from corporate_actions
            where symbol in (select unnest(?::varchar[]))
            and ex_date between coalesce(cast(? as date)+1,?) and ?
            order by symbol,ex_date,action_type""",
            params=[sorted(actions), prior, spec.start, spec.end],
        ).pl()
        present = set()
        for session, r in align_conversions(records.iter_rows(named=True), sessions):
            key = r["symbol"], session, r["action_type"]
            if key in present:
                raise ValueError(f"{key[1]} {key[0]} 存在重复权益事件 {key[2]}，暂停记账")
            present.add(key)
            events[session][r["symbol"]].append(r)
        if minute:
            db.execute("create temp table scope as select unnest(?) symbol", [sorted(selected)])
            start = time.fromisoformat(spec.costs.window_from)
            end = time.fromisoformat(spec.costs.window_to)
            stamps = [
                time(m // 60, m % 60)
                for m in [*range(575, 691, 5), *range(785, 901, 5)]
                if start <= time(m // 60, m % 60) <= end
            ]
            if not stamps:
                raise ValueError("窗口内没有 5 分钟结束时点")
            sql = """select trade_date,symbol,avg(close),sum(amount)/nullif(sum(volume),0),sum(volume)
                from minute_bars_5m semi join scope using(symbol)
                where trade_date between ? and ? and cast(bar_time as time) in (select unnest(?))
                group by 1,2 having count(*)=? and count(distinct bar_time)=? and sum(volume)>0"""
            rows = db.execute(
                sql, [spec.start, spec.end, stamps, len(stamps), len(stamps)]
            ).fetchall()
            for day, sym, twap, vwap, vol in rows:
                windows[day][sym] = (twap if spec.costs.execution == "twap" else vwap, vol)
            if not rows:
                raise ValueError("所选区间没有完整的 5 分钟执行窗口")
    return events, windows


def ranks_for(scores, spec, schedule):
    rankings = defaultdict(dict)
    groups = {}
    for group, df in scores.items():
        p = spec.pools[group]
        items = (
            df.filter(pl.col("trade_date").is_in(schedule))
            .group_by("trade_date", maintain_order=True)
            .head(p.count + p.retain)
        )
        for d, code, score, vol in items.iter_rows():
            rankings[d].setdefault(group, []).append((code, score, vol))
            groups[code] = group
    return dict(rankings), groups


def history_for(panel, window=60):
    return History(panel, window)


def prepare(panel, scores, spec):
    timeline = decision_schedule(panel.days, spec)
    days = timeline.days
    if len(days) < 2:
        raise ValueError("验证结束后至少需要两个交易日进行回放")
    schedule = timeline.scheduled
    rankings, groups = ranks_for(scores, spec, schedule)
    if not groups:
        raise ValueError("无可用候选。请检查证券池、选股条件与回看期。")
    bars = BarIndex(panel, groups)
    events, windows = inputs(panel.version, spec, groups)
    return days, set(schedule), dict(rankings), groups, bars, events, windows


def simulate(panel, prepared, spec, progress):
    days, schedule, rankings, groups, bars, events, windows = prepared
    account = Account(spec, groups)
    decisions = []
    history = history_for(panel, spec.risk_window)
    for i, d in enumerate(days):
        if i % max(1, len(days) // 18) == 0:
            progress(55 + int(38 * i / len(days)), f"vn.py 逐日回放 {i + 1}/{len(days)}")
        needed = account.held() | account.pending.keys()
        needed.update(row[0] for picks in rankings.get(d, {}).values() for row in picks)
        todays = bars.on(d, needed)
        account.advance(d, todays, events.get(d, {}), windows.get(d, {}))
        if d in schedule and not rankings.get(d) and not account.stopped:
            account.notes.add(f"{d} 缺少可用信号，本期保持持仓。")
            continue
        if d in schedule or account.stopped:
            audit = {}
            chosen = (
                {}
                if account.stopped
                else allocate(spec, d, rankings.get(d, {}), account.held(), history, audit)
            )
            decisions.append(
                {
                    "date": str(d),
                    "allocation": audit,
                    "targets": chosen,
                    "cash_weight": 1 - sum(t["weight"] for t in chosen.values()),
                    "reason": "drawdown_stop" if account.stopped else "rebalance",
                }
            )
            account.target(d, chosen, todays)
    out = report(account, panel.benchmark, spec)
    out.update(
        {
            "decisions": decisions,
            "pending": account.pending,
            "notes": sorted(set(panel.notes) | account.notes),
        }
    )
    if not out["trades"]:
        out["notes"].append("没有成交。检查样本长度、资金、手数及执行窗口。")
    return out


def uses_views(spec):
    return spec.target_mode in ("views", "posterior") and bool(spec.views)


def without_views(spec):
    """Change only the subjective adjustment, keeping allocation and costs intact."""
    return (
        spec.model_copy(update={"target_mode": "fixed", "views": [], "sensitivity": False})
        if uses_views(spec)
        else spec
    )


def shadow_result(actual, pure, *, keep_decisions=False):
    """Net differences already include the separate costs on each path."""
    pairs = list(zip(pure["daily"], actual["daily"], strict=True))
    if not pairs or any(a["date"] != b["date"] for a, b in pairs):
        raise ValueError("观点对照的交易日不一致")
    result = {
        "summary": pure["summary"],
        "pnl_difference": actual["summary"]["pnl"] - pure["summary"]["pnl"],
        "extra_cost": actual["summary"]["cost"] - pure["summary"]["cost"],
        "alerts": len(pure.get("account_checks", {}).get("exceptions", [])),
        "daily": [
            {"date": a["date"], "base": a["net"], "adjusted": b["net"], "gap": b["net"] - a["net"]}
            for a, b in pairs
        ],
    }
    if keep_decisions:
        # A later shared account needs the actual order of targets and dates, not
        # the difference between two already-netted single-strategy PnL curves.
        result["decisions"] = [
            {"date": d["date"], "targets": d["targets"]} for d in pure["decisions"]
        ]
    return result


def run(spec: Experiment, progress=lambda *args: None, *, evaluation_only=False):
    progress(3, "锁定数据版本与依赖")
    spec = spec.params(version=manifest(spec.version)["version"])
    study = None
    if spec.tuning:
        from quantminer.tuning import select

        spec, study = select(spec, progress)
    progress(10, "只读查询行情、复权、状态与历史资产池")
    panel = load_panel(spec)
    progress(30, "截面评价、分层收益与因子相关性")
    evaluation, scores = evaluate(panel, spec)
    out = {
        "spec": spec.model_dump(mode="json"),
        "version": panel.version,
        "universe": panel.counts,
        "evaluation": evaluation,
        "notes": panel.notes,
        "factors": list(requested(spec)),
    }
    if spec.holdout_only:
        panel.notes.append(
            f"仅在 {spec.validation_end} 之后评价信号和撮合。训练与验证期不计入累计收益。"
        )
    if study:
        out["tuning"] = study
    if not evaluation_only:
        progress(48, "构建调仓日与委托所需原价行情")
        prepared = prepare(panel, scores, spec)
        out.update(simulate(panel, prepared, spec, progress))
        if uses_views(spec):
            progress(93, "同区间纯量化基准对照")
            pure = simulate(panel, prepared, without_views(spec), lambda *args: None)
            out["shadow"] = shadow_result(out, pure, keep_decisions=True)
            out["notes"].append(
                "对照实验固定选券规则和费用，仅关闭观点影响。事后输入的观点不视为事前预测。"
            )
        if spec.sensitivity:
            scenarios = {"1": out["summary"]}
            for mult in (0.5, 2):
                progress(94, f"交易成本 ×{mult} 重新撮合")
                changed = spec.model_copy(
                    update={"costs": spec.costs.sensitivity_case(mult), "sensitivity": False}
                )
                scenarios[str(mult)] = simulate(panel, prepared, changed, lambda *a: None)[
                    "summary"
                ]
            out["sensitivity"] = scenarios
        out["engine"] = "vn.py Alpha 4.5.0"
        out["conventions"] = {
            "dividend": "按除息日确认税前应收。支付日收盘后入账，缺少支付日不得再投资。",
            "pnl": "当日收盘权益变化，交易费和滑点已扣，累计以初始资金为基准",
            "turnover": "每日买卖成交额之和 / 日初权益（双边）",
            "regime": "价格基准近20日收益超过正负3%划分涨跌，仅作事后统计",
            "ic": "当日截面因子与未来指定交易日收盘收益的相关系数，缺失收益不参与评价",
            "execution": "研究假设，费率可配置，开盘成交以信号日成交量限额。主板及ETF按10%、科创与改革后创业板按20%模拟，未覆盖所有特殊规则。",
        }
    progress(99, "核对权益，生成可复现实验记录")
    out["fingerprint"] = digest(out)
    return out
