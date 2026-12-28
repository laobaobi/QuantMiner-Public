"""Check event evidence between consecutive factor observations, never impute dates."""

from quantminer.runtime import sql_rows


# An event during a suspension may only be visible in the next factor print.
# Keep the interval identical for yearly totals, validation and drill-down.
def _intervals(trial):
    source = "trial.main.corporate_actions" if trial else "corporate_actions"
    return f"""
        with quotes as (
            select symbol,trade_date,factor,
                   lag(factor) over w as prev_factor, lag(trade_date) over w as previous
            from adj_factors where adjust_type='hfq' and trade_date<=?
            and symbol in (select symbol from instruments where asset_type='stock'
                           and right(symbol,3) in ('.SH','.SZ'))
            window w as (partition by symbol order by trade_date)
        ), shifted as (
            select symbol,trade_date,previous,factor/prev_factor-1 as delta
            from quotes where prev_factor>0 and abs(factor/prev_factor-1)>.0005
        ), seen as (
            select s.symbol,s.trade_date,s.previous,s.delta,max(a.ex_date) as last_event
            from shifted s left join {source} a on s.symbol=a.symbol
                 and a.ex_date>s.previous and a.ex_date<=s.trade_date
            group by all
        )
    """


def event_coverage(db, day, *, trial=False):
    return sql_rows(
        db,
        _intervals(trial)
        + """
        select year(trade_date) as yr,count(*) as changes,
               count(*) filter(where last_event=trade_date) as same_day,
               count(*) filter(where last_event<trade_date) as between_quotes,
               count(*) filter(where last_event is null) as unresolved,
               count(distinct symbol) filter(where last_event is null) as names_at_risk,
               max(abs(delta)) filter(where last_event is null) as largest
        from seen group by 1 order by 1
    """,
        [day],
    )


def gaps(db, day, *, trial=False):
    """Return immutable evidence only. Returns describe the observation interval, which may span several days."""
    sql = (
        _intervals(trial)
        + """
        , unmatched as materialized (
            select *,count(*) over () as total
            from seen where last_event is null
            order by abs(delta) desc,symbol,trade_date
            limit 5000
        ), points as (
            select distinct symbol,trade_date from unmatched
            union
            select symbol,previous as trade_date from unmatched
        ), prices as materialized (
            select symbol,trade_date,min(close) as px,count(*) as n
            from daily_bars semi join points using(symbol,trade_date)
            group by 1,2
        )
        select s.symbol,s.previous,s.trade_date,s.delta,s.total,
           s.trade_date-s.previous as calendar_days,
           if(p.n=1,p.px,null) as prior_close,
           if(d.n=1,d.px,null) as close,
           if(p.n=1 and d.n=1 and p.px>0 and d.px>0,d.px/p.px-1,null) as raw_return,
           if(p.n=1 and d.n=1 and p.px>0 and d.px>0,
             d.px/p.px*(s.delta+1)-1,null) as adjusted_return
        from unmatched s
        left join prices p on s.symbol=p.symbol and s.previous=p.trade_date
        left join prices d on s.symbol=d.symbol and s.trade_date=d.trade_date
        order by abs(s.delta) desc,s.symbol,s.trade_date
        """
    )
    rows = sql_rows(db, sql, [day])
    total = rows[0]["total"] if rows else 0
    for r in rows:
        del r["total"]
    return {"rows": rows, "total": total, "cutoff": day, "truncated": len(rows) < total}
