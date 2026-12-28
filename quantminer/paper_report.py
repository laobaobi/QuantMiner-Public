"""Account reports over the actual statement calendar; never project today's holdings backwards."""

from __future__ import annotations

from collections import defaultdict
from contextlib import contextmanager
from datetime import date
from math import fsum, isclose, isfinite, sqrt
from statistics import fmean, stdev

from quantminer import store, versions
from quantminer.runtime import digest
from quantminer.spec import INDICES, POOL_NAMES

PERIODS = {"day": "日报", "week": "周报", "month": "月报", "quarter": "季报", "year": "年报"}


def period(d, frequency):
    label = {
        "day": str(d),
        "week": f"{d.isocalendar().year}-W{d.isocalendar().week:02d}",
        "month": str(d)[:7],
        "quarter": f"{d.year}-Q{1 + (d.month - 1) // 3}",
        "year": str(d.year),
    }.get(frequency)
    if not label:
        raise ValueError("请选择日、周、月、季或年报")
    return label


def periods(days, frequency):
    if not days or days != sorted(set(days)):
        raise ValueError("没有账本记录或交易日顺序异常")
    first = 0
    result = []
    for i, day in enumerate(days):
        label = period(day, frequency)
        if i + 1 < len(days) and period(days[i + 1], frequency) == label:
            continue
        result.append(
            {
                "period": label,
                "first": str(days[first]),
                "last": str(day),
                "days": i - first + 1,
                "start_of_book": first == 0,
                "end_of_book": i == len(days) - 1,
            }
        )
        first = i + 1
    return result[::-1]


def reference(statements, symbol, previous):
    """Pair each return with both closes from that statement's own version."""
    windows = defaultdict(list)
    for item in statements:
        day = item["trade_day"]
        windows[item["version"]].append((previous or day, day))
        previous = day
    result = {}
    for version, pairs in windows.items():
        if versions.manifest(version)["content"]["as_of"] < str(pairs[-1][1]):
            raise ValueError("模拟结算版本早于账本日期")
        with versions.reader(version, tables=["index_bars", "trading_calendar"]) as db:
            start, end = pairs[0][0], pairs[-1][1]
            rates = db.execute(
                """select trade_date, close from index_bars where frequency='1d'
                    and symbol=? and trade_date between ? and ?""",
                [symbol, start, end],
            ).fetchall()
            prices = dict(rates)
            if len(prices) != len(rates):
                raise ValueError("同一行情版本出现重复的基准点位")
            sessions = [
                r[0]
                for r in db.execute(
                    """select trade_date from trading_calendar
                      where trade_date between ? and ? and is_trading order by trade_date""",
                    [start, end],
                ).fetchall()
            ]
            order = {d: i for i, d in enumerate(sessions)}
            if len(order) != len(sessions):
                raise ValueError("行情版本的交易日历存在重复日期")
            for a, b in pairs:
                if a not in order or b not in order or order[b] - order[a] != int(b > a):
                    raise ValueError("账本日期与版本交易日历不连续，暂不生成该期分析")
                if all(prices.get(t) and isfinite(prices[t]) and prices[t] > 0 for t in (a, b)):
                    result[str(b)] = float(prices[b] / prices[a] - 1)
    return result


def equal(a, b, subject):
    if not isclose(a, b, rel_tol=1e-11, abs_tol=0.005):
        raise ValueError(subject + "无法对账，请先检查模拟账本")


def totals(items, field):
    return fsum(v[field] for v in items)


def risk(rows, opening):
    peak = opening
    worst = 0.0
    for item in rows:
        peak = max(peak, item["equity"])
        worst = min(worst, item["equity"] / peak - 1)
    return worst, rows[-1]["equity"] / peak - 1


def dividend_flow(journals):
    """Cross-check accruals, delayed confirmations and releases independently of PnL."""
    prior = None
    accrued = []
    credited = []
    learned = set()
    settled = set()
    for j in journals:
        d = j["day"]["date"]
        opening = j["dividend_opening"]
        closing = j["day"]["receivable"]
        if not (isfinite(opening) and opening >= 0 and isfinite(closing) and closing >= 0):
            raise ValueError("应收股息余额异常")
        if prior is not None:
            equal(opening, prior, "股息跨日衔接")
        add = fsum(r["gross"] for r in j["events"] if r["kind"] == "cash_dividend")
        equal(add, fsum(p.get("dividend", 0) for p in j["positions"]), "应计股息")
        for r in j.get("payment_confirmations", []):
            key = r["code"], r["ex_date"]
            if (
                key in learned
                or key in settled
                or r["ex_date"] >= d
                or r["confirmed_on"] != d
                or not r.get("source")
                or not r.get("due")
                or r["due"] < r["ex_date"]
            ):
                raise ValueError("股息补证冲突或重复")
            learned.add(key)
        releases = j.get("dividend_receipts", [])
        for r in releases:
            key = r["code"], r["ex_date"]
            if (
                key in settled
                or not r.get("source")
                or not r.get("due")
                or not r["ex_date"] <= r["due"] <= d
                or r.get("confirmed_on", d) > d
                or not r["amount"] > 0
                or not isfinite(r["amount"])
            ):
                raise ValueError("股息提前到账或重复记账")
            equal(r["amount"], r["quantity"] * r["terms"]["cash_dividend"], "到账股息")
            settled.add(key)
        paid = totals(releases, "amount")
        equal(opening + add - paid, closing, "应收股息流转")
        accrued.append(add)
        credited.append(paid)
        prior = closing
    return {
        "opening": journals[0]["dividend_opening"],
        "accrued": fsum(accrued),
        "credited": fsum(credited),
        "count": len(settled),
        "confirmed": len(learned),
        "closing": prior,
    }


def summarize(account, statements, span, frequency, anchor, references):
    journals = [s["journal"] for s in statements]
    rows = [j["day"] for j in journals]
    first = span["start_of_book"]
    if (
        not rows
        or len(rows) != span["days"]
        or rows[0]["date"] != span["first"]
        or rows[-1]["date"] != span["last"]
    ):
        raise ValueError("报告期与账本不一致")
    legs = (account.get("legs") or {}).get("strategies", {})
    exposure = defaultdict(list)
    groups = defaultdict(list)
    legs_pnl = defaultdict(list)
    curve = []
    market = 1.0
    conditions = {"上涨": [], "下跌": [], "平盘": []}
    missing = []
    previous = anchor
    shadow = []
    count = 0
    for i, (statement, journal, r) in enumerate(zip(statements, journals, rows, strict=True)):
        d = r["date"]
        if (
            str(statement["trade_day"]) != d
            or statement["account"] != account["id"]
            or (i and d <= rows[i - 1]["date"])
        ):
            raise ValueError("报告账户或日期不一致")
        if previous <= 0 or r["equity"] <= 0 or not isfinite(r["return"]):
            raise ValueError("账本含有异常权益或收益率")
        equal(previous + r["pnl"], r["equity"], "每日权益")
        equal(previous * (1 + r["return"]), r["equity"], "每日收益率")
        previous = r["equity"]
        positions = journal["positions"]
        if len({p["code"] for p in positions}) != len(positions):
            raise ValueError("单日证券明细有重复")
        equal(
            totals(positions, "value") + r["cash"] + r["receivable"],
            r["equity"],
            "市值、现金与应收",
        )
        equal(totals(positions, "pnl"), r["pnl"], "证券损益")
        for field in ("fees", "slippage"):
            equal(totals(journal["trades"], field), r[field], "成交成本")
        for p in positions:
            if p["date"] != d:
                raise ValueError("证券损益日期不符")
            exposure[p["code"]].append(p["pnl"])
            groups[p["group"]].append(p["pnl"])
        if legs:
            balances = journal["sleeves"]["balances"]
            if len(balances) != len(legs) or {b["leg"] for b in balances} != set(legs):
                raise ValueError("子策略清单不一致")
            equal(totals(balances, "pnl"), r["pnl"], "子策略损益")
            for b in balances:
                legs_pnl[b["leg"]].append(b["pnl"])
        if journal.get("shadow"):
            plain = journal["shadow"]["day"]
            if plain["date"] != d:
                raise ValueError("无观点对照日期不符")
            shadow.append(plain["pnl"])
        change = references.get(d)
        if change is None:
            missing.append(d)
        else:
            if not isfinite(change) or change <= -1:
                raise ValueError("基准收益异常")
            market *= 1 + change
            if i or not first:
                conditions["上涨" if change > 0 else "下跌" if change < 0 else "平盘"].append(
                    r["return"]
                )
        count += len(journal["trades"])
        curve.append(
            {
                "date": d,
                "pnl": r["equity"] - anchor,
                "net": r["equity"] / anchor - 1,
                "market": market - 1 if not missing else None,
            }
        )
    if shadow and len(shadow) != len(rows):
        raise ValueError("无观点对照未覆盖报告期")
    last = rows[-1]
    profit = last["equity"] - anchor
    equal(totals(rows, "pnl"), profit, "本期净损益")
    returns = [x["return"] for x in rows[int(first) :]]
    if missing:
        for point in curve:
            point["market"] = None
    worst, current = risk(rows, anchor)
    held = sorted(
        (p for p in journals[-1]["positions"] if p["qty"] > 0),
        key=lambda p: (-p["value"], p["code"]),
    )
    weights = {p["code"]: p["weight"] for p in held}
    target = journals[-1].get("targets")
    plan = []
    if target is not None:
        for code in sorted(set(weights) | set(target)):
            actual = weights.get(code, 0)
            wanted = target.get(code, {}).get("weight", 0)
            plan.append({"code": code, "weight": actual, "target": wanted, "gap": wanted - actual})
        plan.sort(key=lambda r: -abs(r["gap"]))

    def attribution(records, name):
        return sorted(
            (
                {"key": k, "label": name(k), "pnl": fsum(v), "contribution": fsum(v) / anchor}
                for k, v in records.items()
            ),
            key=lambda p: (-abs(p["pnl"]), p["key"]),
        )

    model = account["spec"]
    delivery = sum(len(j.get("events", [])) for j in journals)
    absent = sum(
        1
        for j in journals
        for ev in j.get("events", [])
        if ev.get("kind") == "cash_dividend" and not ev.get("payment")
    )
    net = profit / anchor
    periods_with_rows = [
        {"market": label, "days": len(values), "avg": fmean(values)}
        for label, values in conditions.items()
        if values
    ]
    item = {
        "type": frequency,
        "title": PERIODS[frequency],
        "account": account["name"],
        "id": account["id"],
        **span,
        "version": statements[-1]["version"],
        "versions": len({x["version"] for x in statements}),
        "benchmark": model["benchmark"],
        "benchmark_name": INDICES.get(model["benchmark"], model["benchmark"]),
        "missing_dates": missing,
        "anchor": anchor,
        "equity": last["equity"],
        "pnl": profit,
        "return": net,
        "market": None if missing else market - 1,
        "excess": None if missing else net - (market - 1),
        "volatility": stdev(returns) * sqrt(242) if len(returns) > 1 else None,
        "positive": sum(x > 0 for x in returns) / len(returns) if returns else None,
        "worst": worst,
        "drawdown": current,
        "since_open_drawdown": last["drawdown"],
        "cash": last["cash"],
        "receivable": last["receivable"],
        "positions": len(held),
        "exposure": fsum(weights.values()),
        "concentration": max(weights.values(), default=0),
        "turnover": fmean(x["turnover"] for x in rows[int(first) :]) if returns else None,
        "fees": totals(rows, "fees"),
        "slippage": totals(rows, "slippage"),
        "fills": count,
        "rejected": sum(len(j["rejected"]) for j in journals),
        "events": delivery,
        "unknown_payment": absent,
        "curve": curve,
        "conditions": periods_with_rows,
        "unobserved_days": len(returns) - sum(x["days"] for x in periods_with_rows),
        "sample_size": len(returns),
        "groups": attribution(groups, lambda k: POOL_NAMES.get(k, k)),
        "securities": attribution(exposure, str),
        "legs": attribution(legs_pnl, lambda k: legs[k]["title"]),
        "shadow": None
        if not shadow
        else {"pnl": fsum(shadow), "difference": profit - fsum(shadow)},
        "held": [{k: p[k] for k in ("code", "qty", "value", "weight")} for p in held],
        "plan": plan if target is not None else None,
        "halted": bool(last["stopped"]),
        "from_day": str(statements[0]["trade_day"]),
    }
    if all("dividend_opening" in j for j in journals):
        item["dividend_flow"] = dividend_flow(journals)
    item["proof"] = digest(
        {"format": 1, "statement_versions": [r["version"] for r in statements], "report": item}
    )
    return item


@contextmanager
def statement_book(ident, revision):
    """Keep a single read-only snapshot for both periodic and rolling analyses."""
    with store.db() as conn:
        conn.execute("set transaction isolation level repeatable read, read only")
        account = store.one(
            conn,
            """select id,revision,name,spec,legs,book->>'date' as last,
               book->>'version' as version from accounts where id=%s""",
            (ident,),
        )
        if account["revision"] != revision:
            raise ValueError("账本已经更新，请刷新账户后再阅读")
        days = [
            x["trade_day"]
            for x in conn.execute(
                "select trade_day from statements where account=%s order by trade_day", (ident,)
            )
        ]
        if not days or str(days[-1]) != account["last"]:
            raise ValueError("账户与最新结算日期不符")
        yield conn, account, days


def read_period(conn, account, days, start, stop):
    """Read [start, stop) and only the previous close as the opening anchor."""
    if not 0 <= start < stop <= len(days):
        raise ValueError("日结区间超出账户记录")
    previous = days[start - 1] if start else None
    ident = account["id"]
    opening = (
        account["spec"]["capital"]
        if not start
        else float(
            store.one(
                conn,
                "select journal->'day'->>'equity' as x from statements where account=%s and trade_day=%s",
                (ident, previous),
            )["x"]
        )
    )
    data = conn.execute(
        "select * from statements where account=%s and trade_day between %s and %s order by trade_day",
        (ident, days[start], days[stop - 1]),
    ).fetchall()
    if [x["trade_day"] for x in data] != days[start:stop]:
        raise ValueError("报告期间的日结记录不完整")
    return previous, opening, data


def fetch(ident, revision, frequency, until=None):
    with statement_book(ident, revision) as (conn, a, days):
        spans = periods(days, frequency)
        selected = next((s for s in spans if s["last"] == until), None) if until else spans[0]
        if selected is None:
            raise ValueError("未找到该自然报告期")
        i = days.index(date.fromisoformat(selected["first"]))
        previous, opening, data = read_period(conn, a, days, i, i + selected["days"])
    comparison = reference(data, a["spec"]["benchmark"], previous)
    return {
        "periods": spans,
        "report": summarize(a, data, selected, frequency, opening, comparison),
    }


def render(report, proof):

    if not proof or proof != report["proof"]:
        raise ValueError("报告版本已变化，请刷新后下载")
    # Pass only validated data to a short-lived, optional renderer.
    raise ValueError("公开示例只生成 HTML 报告，不包含私有 PDF 渲染环境。")
