"""Explain reported valuation exceptions without revising a ledger or a return.

A missing close alone never proves suspension. Only an unambiguous, matching
suspension in the pinned version without a printed daily bar is explained.
No inference uses another research release, the current directory or a trial lake.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import date

from quantminer import artifacts, versions
from quantminer.partitions import Window

NO_CLOSE = "持仓缺少有效收盘价，按前值扣除已确认权益估值。"
EVENT = "复权变动超过 5 bp 且缺对应权益事件，原价损益待复核。"
FACTORS = "持仓缺少有效复权因子，权益变化待复核。"
REFERENCE = "停牌期间收盘价未经确认，按前值扣除权益估值至恢复交易。"
LIMIT = 60_000


def missing_quotes(conn, keys):
    """Return (symbol, date) pairs with exactly one negative trading record.

    Join only to symbols & sessions mentioned by the verified report. The two
    checks deliberately disallow a second status or a contradictory print.
    """
    if not keys:
        return set()
    pairs = sorted(keys)
    sql = """
        with wanted as (
            select unnest(?::varchar[]) symbol, unnest(?::date[]) trade_date
        ), suspended as (
            select t.symbol,t.trade_date
            from trading_status t join wanted using(symbol,trade_date)
            group by t.symbol,t.trade_date
            having count(*)=1 and bool_and(t.status='suspended' and t.is_trading is false)
        )
        select s.symbol,s.trade_date from suspended s
        anti join daily_bars b using(symbol,trade_date)
    """
    return set(conn.execute(sql, [[c for c, _ in pairs], [d for _, d in pairs]]).fetchall())


def kind(reason):
    if reason == EVENT:
        return "event"
    if reason == FACTORS:
        return "factor"
    if reason == NO_CLOSE:
        return "close"
    if reason == REFERENCE:
        return "ex_rights"
    if "退市" in reason and "清算" in reason:
        return "delist"
    return "other"


def classify(version, issues):
    if not isinstance(version, str) or not re.fullmatch("[a-f0-9]{64}", version):
        raise ValueError("缺少原始研究版本，未使用最新版代替")
    if not isinstance(issues, list) or len(issues) > LIMIT:
        raise ValueError("一次仅支持核对六万条以内的估值记录")
    pairs = []
    labels = []
    for row in issues:
        if (
            not isinstance(row, dict)
            or not isinstance(row.get("reason"), str)
            or not re.fullmatch(r"[0-9]{6}\.(SH|SZ)", str(row.get("code", "")))
        ):
            raise ValueError("估值记录缺少沪深证券或原因")
        day = date.fromisoformat(str(row.get("date")))
        if day.isoformat() != row["date"]:
            raise ValueError("估值日格式无效")
        pairs.append((row["code"], day))
        labels.append(kind(row["reason"]))
    pending = {k for k, t in zip(pairs, labels, strict=True) if t == "close"}
    if pending:
        dates = [d for _, d in pending]
        symbols = sorted({c for c, _ in pending})
        scope = Window(min(dates), max(dates), tuple(symbols) if len(symbols) <= 120 else ())
        with versions.reader(version, ["daily_bars", "trading_status"], window=scope) as conn:
            proof = missing_quotes(conn, pending)
        for i, pair in enumerate(pairs):
            if pair in proof and labels[i] == "close":
                labels[i] = "suspension"
    totals = Counter(labels)
    groups = {
        k: {
            "count": v,
            "symbols": len({pair[0] for pair, t in zip(pairs, labels, strict=True) if t == k}),
        }
        for k, v in sorted(totals.items())
    }
    return {
        "version": version,
        "labels": labels,
        "groups": groups,
        "total": len(labels),
        "unresolved": len(labels) - totals["suspension"],
        "symbols": len({c for c, _ in pairs}),
    }


def review(ident):
    if not re.fullmatch(r"[0-9a-f]{32}", ident):
        raise ValueError("无效的研究编号")
    report = artifacts.read_result(ident)
    if not report.get("daily"):
        raise ValueError("需要带交易日账本的报告")
    return classify(report.get("version"), report["account_checks"]["exceptions"])


def paper_review(ident, revision, version, shadow=False):
    """Scope each query to entries settled using exactly one version."""
    from quantminer import store

    if not re.fullmatch(r"[0-9a-f]{32}", ident) or not re.fullmatch(r"[0-9a-f]{64}", version):
        raise ValueError("无效的账户或研究版编号")
    with store.db() as conn:
        conn.execute("set transaction isolation level repeatable read, read only")
        row = store.one(conn, "select book,revision from accounts where id=%s", (ident,))
        if row["revision"] != revision:
            raise ValueError("模拟账本已经变化，请刷新后重试")
        days = {
            str(x["trade_day"])
            for x in conn.execute(
                "select trade_day from statements where account=%s and version=%s", (ident, version)
            )
        }
    source = row["book"].get("shadow") if shadow else row["book"]
    if not days or not source:
        raise ValueError("缺少这份账本对应的日结凭证")
    issues = [x for x in source.get("exceptions", []) if x["date"] in days]
    result = classify(version, issues)
    return {**result, "revision": revision}
