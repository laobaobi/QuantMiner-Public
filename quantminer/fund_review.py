"""Reconcile published NAV observations against the DaTa daily universe.

An observation date is neither its publication time nor a trade or cash event.
This module is deliberately independent of the portfolio, ledger and ETL engine.
"""

from collections import Counter
from dataclasses import asdict, dataclass
from datetime import date, timedelta

from quantminer.runtime import sql_rows


@dataclass(frozen=True)
class Notice:
    published: str
    halt: str
    liquidation: str
    url: str
    halt_url: str
    distribution: str | None = None


_NOTICES: dict[tuple[str, str], Notice] = {}


def liquidation_notice(symbol, listed, cutoff):
    notice = _NOTICES.get((symbol, str(listed)))
    if notice and date.fromisoformat(str(cutoff)) >= date.fromisoformat(notice.published):
        return asdict(notice)
    return None


# Reproduce steps/fund_nav.py's untargeted selector, bounded by version date.
# Preserve NULL (no classification) separately from affirmative money funds.
_QUERY = """
with p as (select *, (classification_basis <> 'sse_official_subclass:05'
    and coalesce(investment_category,'') <> '货币市场基金') as required
    from etf_profiles where as_of_date=(select max(as_of_date) from etf_profiles where as_of_date<=?))
, n as (select symbol,max(nav_date) as last_nav from fund_nav where nav_date<=? and nav>0 and isfinite(nav) group by 1)
, t as (select symbol,max(trade_date) filter (where volume>0) as last_trade,
    max(volume) filter (where trade_date=?) as volume from daily_bars where trade_date<=? group by 1)
select p.symbol,p.name,p.as_of_date,p.list_date,p.required,
       (p.classification_basis = 'sse_official_subclass:05'
        or coalesce(p.investment_category,'') = '货币市场基金') as money,
       p.investment_category,p.classification_basis,
       n.last_nav, t.last_trade, t.volume, s.status, s.is_trading
from p left join n using(symbol) left join t using(symbol)
left join trading_status s on s.symbol=p.symbol and s.trade_date=? order by p.symbol
"""


def _assess(row, first, day):
    latest = row["last_nav"]
    listed = row["list_date"]
    note = liquidation_notice(row["symbol"], listed, day)
    row["notice"] = note
    row["listing_url"] = None
    in_window = bool(latest and first <= latest <= day)
    row["in_window"] = in_window
    row["stale_days"] = (day - latest).days if latest else None
    # No blanket assumption that a zero volume day means suspension.
    if note:
        if row["last_trade"] and str(row["last_trade"]) >= note["halt"]:
            row["conflict"] = "停牌后有成交记录"
        elif row["is_trading"] or row["status"] == "normal":
            row["conflict"] = "原状态与停牌公告不符"
    if not row["required"]:
        return "money" if row["money"] else "unclassified"
    if note:
        return "liquidation"
    if in_window:
        return "current" if latest == day else "lag"
    if latest is None and listed and first <= listed <= day:
        return "new"
    return "missing"


_PRIORITY = ("missing", "new", "liquidation", "unclassified", "lag", "current", "money")


def reconcile(db, cutoff):
    day = date.fromisoformat(str(cutoff))
    first = day - timedelta(days=10)
    rows = sql_rows(db, _QUERY, [day] * 5)
    if not rows:
        raise ValueError("该版本截至研究日没有可用的 ETF 目录")
    if len({r["symbol"] for r in rows if r["symbol"]}) != len(rows):
        raise ValueError("ETF 目录或交易状态存在重复或空代码，请先核验当日记录")
    for row in rows:
        row["group"] = _assess(row, first, day)
        row["priority"] = bool(
            (row["required"] and not row["in_window"])
            or row["notice"]
            or row["group"] == "unclassified"
        )
    rows.sort(key=lambda r: (_PRIORITY.index(r["group"]), -(r["stale_days"] or 0), r["symbol"]))
    required = [r for r in rows if r["required"]]
    covered = sum(r["in_window"] for r in required)
    return {
        "cutoff": day,
        "first": first,
        "profile_date": rows[0]["as_of_date"],
        "total": len(rows),
        "requested": len(required),
        "covered": covered,
        "gaps": len(required) - covered,
        "same_day": sum(r["last_nav"] == day for r in required),
        "conflicts": sum("conflict" in r for r in rows),
        "groups": dict(Counter(r["group"] for r in rows)),
        "rows": rows,
    }
