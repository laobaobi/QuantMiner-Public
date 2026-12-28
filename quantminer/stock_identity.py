"""One eligible series per verified 1:1 exchange-code transition.

Raw source histories remain queryable, including the retired ticker. A
continuous vendor key is only a join key. Dates and tie-breaks use the code
on the exchange at that time. Similar prices never establish an identity.
"""

from datetime import date
from functools import lru_cache

import polars as pl
from cnequity.domain.security_identifiers import identifier_changes


# Only the upstream public identity map is available here.
@lru_cache(maxsize=1)
def changes():
    items = tuple(identifier_changes())
    labels = set()
    for item in items:
        if (
            item.share_ratio != 1.0
            or item.predecessor[-3:] != item.successor[-3:]
            or labels.intersection((item.predecessor, item.successor))
        ):
            raise ValueError("当前研究仅支持已核验、同交易所、一对一的独立换码")
        labels.update((item.predecessor, item.successor))
    return items


def candidates(pool, first, as_of):
    if not pool or not pool.budget:
        return ()
    chosen = set(pool.symbols)
    result = []
    for item in changes():
        if item.effective_date > as_of:
            continue
        if item.predecessor in chosen or item.predecessor in pool.allocations:
            raise ValueError(
                f"{item.predecessor} 于 {item.effective_date} 换码。"
                f"请仅用连续研究代码 {item.successor}，原始记录仍可按旧代码查询。"
            )
        if first < item.effective_date and (not chosen or item.successor in chosen):
            result.append(item)
    return tuple(result)


def check_twins(db, pairs, first, last):
    """Check for missing prices, conflicting status, or a missing successor.

    Require one continuous bar for every retired-code trade before removing
    the old feed. Lots and turnover can differ by source and are never added.
    """
    if not pairs:
        return []
    rows = db.execute(
        """
        with ids as (
           select unnest(?::varchar[]) old_id, unnest(?::varchar[]) new_id,
                  unnest(?::date[]) cut
        ), prices as materialized (
           select b.symbol,b.trade_date,b.open,b.high,b.low,b.close,b.volume,
                  s.is_trading,s.status,s.risk_warning,a.factor
           from daily_bars b left join trading_status s using(symbol,trade_date)
           left join (select * from adj_factors where adjust_type='hfq') a using(symbol,trade_date)
           where b.symbol in (select old_id from ids union all select new_id from ids)
             and b.trade_date between ? and ? and b.volume>0
        )
        select old_id,new_id,count(*) n,count(distinct a.trade_date) sessions,
            countif(b.close is null or b.open is distinct from a.open
              or b.high is distinct from a.high or b.low is distinct from a.low
              or b.close is distinct from a.close or b.status is distinct from a.status
              or b.risk_warning is distinct from a.risk_warning
              or b.is_trading is distinct from a.is_trading
              or coalesce(a.factor,0)<=0 or coalesce(b.factor,0)<=0
              or not isfinite(a.factor/b.factor) or abs(a.factor/b.factor-1)>1e-6) conflicts,
            countif(b.volume<>a.volume) volume_diff
        from ids join prices a on old_id=a.symbol and a.trade_date<cut
          left join prices b on new_id=b.symbol and a.trade_date=b.trade_date
        group by old_id,new_id order by old_id
        """,
        [
            [e.predecessor for e in pairs],
            [e.successor for e in pairs],
            [e.effective_date for e in pairs],
            first,
            last,
        ],
    ).fetchall()
    evidence = {e.predecessor: e for e in pairs}
    result = []
    for prior, key, n, sessions, conflicts, different in rows:
        if conflicts or n != sessions:
            raise ValueError(f"{prior} 与 {key} 换码前量价或状态证据冲突，暂停相关区间研究")
        event = evidence[prior]
        result.append(
            {
                "former": prior,
                "key": key,
                "change": str(event.effective_date),
                "overlap": n,
                "volume_difference": different,
                "notice": event.announcement_url,
                "sha256": event.document_sha256,
            }
        )
    return result


def single_series(universe, proofs, pairs):
    removed = {event.predecessor for event in pairs}
    missing = {x["key"] for x in proofs} - set(universe)
    if missing:
        raise ValueError("研究期缺乏连续证券身份依据 " + ", ".join(sorted(missing)))
    return [code for code in universe if code not in removed]


def sort_scores(frame, identities):
    """Break ties with the effective code. Keep the stable key for joins."""
    if not identities:
        return frame.sort(["trade_date", "score", "symbol"], descending=[False, True, False])
    code = pl.col("symbol")
    for item in identities:
        code = (
            pl.when(
                (pl.col("symbol") == item["key"])
                & (pl.col("trade_date") < date.fromisoformat(item["change"]))
            )
            .then(pl.lit(item["former"]))
            .otherwise(code)
        )
    return frame.sort(["trade_date", "score", code], descending=[False, True, False])


def exchange_code(key, day):
    when = day if type(day) is date else date.fromisoformat(str(day))
    for event in changes():
        if key in (event.predecessor, event.successor):
            return event.predecessor if when < event.effective_date else event.successor
    return key
