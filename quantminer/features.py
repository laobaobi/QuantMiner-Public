"""Time-aware supplementary inputs. No external I/O or signal calculation."""

from datetime import timedelta

import polars as pl

FLOW = {"main_net_inflow", "large_net_inflow"}
VALUE = {"total_mv", "float_mv", "pe_ttm", "pb"}
MINUTE = {"intraday_rv", "late_volume", "midday_return"}
REPORT = {"current_assets", "current_debt", "operating_in", "operating_out"}
INDUSTRY = {"sector"}


def inputs(spec, fields):
    out = set(fields)
    if spec.neutralize in ("size", "both") or any(
        p.weight == "market_cap" for p in spec.pools.values()
    ):
        out.add("total_mv")
    if spec.neutralize in ("industry", "both"):
        out.add("sector")
    return out


def risk_needed(spec):
    from quantminer.optimization import METHODS

    return bool(
        spec.vol_target
        or spec.target_mode == "posterior"
        or any(p.weight in METHODS for p in spec.pools.values())
    )


def lookback(spec):
    from quantminer.factors import requested, required_rows

    return max(
        21,
        spec.min_history,
        spec.risk_window + 1 if risk_needed(spec) else 0,
        *[required_rows(f) for f in requested(spec).values()],
    )


def dependencies(fields):
    mapping = (
        (VALUE, "valuation_metrics"),
        (MINUTE, "minute_bars_5m"),
        (FLOW, "fund_flow"),
        (REPORT, "financial_statement_items"),
        (INDUSTRY, "industry_members"),
    )
    return {dataset for group, dataset in mapping if fields & group}


def price_series(db, first, last):
    """Exactly 48 valid 5m endpoints. Do not replace missing intervals with zeros."""
    return db.sql(
        """
        with minutes as (
            select trade_date, symbol, bar_time,open,close,volume,
                   hour(bar_time)*60+minute(bar_time) as slot
            from minute_bars_5m semi join scope using(symbol)
            where trade_date between ? and ? and second(bar_time)=0
        )
        select trade_date,symbol,
               sqrt(sum(pow(ln(close/open),2))) intraday_rv,
               sum(volume) filter (where slot>870) / nullif(sum(volume),0) late_volume,
               max(close) filter (where slot=690) / arg_min(open,slot)-1 midday_return
        from minutes
        where ((slot between 575 and 690) or (slot between 785 and 900)) and slot%5=0
            and isfinite(close) and close>0 and isfinite(open) and open>0 and volume>=0
        group by symbol,trade_date
        having count(*)=48 and count(distinct slot)=48 and sum(volume)>0
        """,
        params=[first, last],
    ).pl()


def money_flow(db, first, last):
    # Retain a record only on the first decision session in which it was observed.
    return db.sql(
        """
        with snapshots as (
          select symbol,trade_date as business_day,main_net_inflow,large_net_inflow,
             greatest(trade_date,timezone('Asia/Shanghai',fetched_at)::date) as seen,
             fetched_at
          from fund_flow semi join scope using(symbol)
          where trade_date between ? - interval '7 day' and ? and fetched_at is not null
        ), sessions as (
           select trade_date from trading_calendar where is_trading and trade_date<=?
        )
        select symbol,trade_date,main_net_inflow,large_net_inflow
        from snapshots s asof join sessions t on s.seen<=t.trade_date
        where trade_date<=business_day+7 and trade_date>=?
        qualify row_number() over(partition by symbol,trade_date order by business_day desc,fetched_at desc)=1
        """,
        params=[first, last, last, first],
    ).pl()


def classifications(db, first, last):
    return db.sql(
        """
        select symbol,as_of_date,timezone('Asia/Shanghai',fetched_at)::date observed,
           greatest(as_of_date,observed) as seen,l1_code as sector
        from industry_members semi join scope using(symbol)
        where as_of_date between ? and ? and classification_system='eastmoney'
           and fetched_at is not null and l1_code is not null
           and timezone('Asia/Shanghai',fetched_at)::date<=?
        qualify as_of_date=max(as_of_date) over(partition by symbol order by seen
              range between unbounded preceding and current row)
            and row_number() over(partition by symbol,seen order by as_of_date desc, fetched_at desc,l1_code)=1
        """,
        params=[first - timedelta(days=7), last, last],
    ).pl()


def accounts(db, first, last):
    """The four columns are matched in the same reporting period and vintage."""
    return db.sql(
        """
        with original as (
          select symbol,report_period,statement_type,announce_date,item_code,item_value,observed_at,
              greatest(announce_date,timezone('Asia/Shanghai',observed_at)::date,
                 timezone('Asia/Shanghai',source_published_at)::date,
                 timezone('Asia/Shanghai',available_at)::date,
                 timezone('Asia/Shanghai',fetched_at)::date) as seen
          from financial_statement_items semi join scope using(symbol)
          where vintage_kind='original' and evidence>=2 and consolidation='consolidated'
            and source='eastmoney_f10' and observed_at is not null and announce_date between ? and ?
            and fetched_at is not null and isfinite(item_value)
            and regexp_matches(report_period,'^[0-9]{4}Q[1-4]$')
            and ((statement_type='balance' and item_code in ('total_current_assets','total_current_liab'))
                 or (statement_type='cashflow' and item_code in ('total_operate_inflow','total_operate_outflow')))
        ), paired as (
          -- A revision_id identifies one item, not the statement. Never combine
          -- items from two different observations merely because seen dates match.
          select symbol,report_period,statement_type,announce_date,seen,observed_at,
            arg_max(item_value,observed_at) filter(where item_code='total_current_assets') current_assets,
            arg_max(item_value,observed_at) filter(where item_code='total_current_liab') current_debt,
            arg_max(item_value,observed_at) filter(where item_code='total_operate_inflow') operating_in,
            arg_max(item_value,observed_at) filter(where item_code='total_operate_outflow') operating_out
          from original where seen<=? group by 1,2,3,4,5,6 having count(*)=2 and count(distinct item_code)=2
        )
        select * exclude(observed_at) from paired
        qualify report_period=max(report_period) over(partition by symbol,statement_type order by seen
              range between unbounded preceding and current row)
            and row_number() over(partition by symbol,seen,statement_type order by report_period desc,announce_date desc,observed_at desc)=1
        """,
        params=[first - timedelta(days=180), last, last],
    ).pl()


def lagged(bars, observations, names, stamp, limit):
    # Chronological at the instrument level, never join an observation made later.
    by = ["symbol", "trade_date"]
    obs = observations.select("symbol", "seen", stamp, *names).sort("symbol", "seen")
    data = bars.sort(by).join_asof(
        obs,
        left_on="trade_date",
        right_on="seen",
        by="symbol",
        check_sortedness=False,
        strategy="backward",
        tolerance=f"{limit}d",
    )
    return data.with_columns(
        [
            pl.when((pl.col("trade_date") - pl.col(stamp)).dt.total_days() <= limit)
            .then(pl.col(n))
            .alias(n)
            for n in names
        ]
    ).drop(stamp, "seen")


def enrich(db, bars, fields, first, last, notes):
    def exact(frame, names):
        return bars.join(
            frame.select("symbol", "trade_date", *names),
            on=["symbol", "trade_date"],
            how="left",
            validate="m:1",
        )

    if fields & MINUTE:
        bars = exact(price_series(db, first, last), sorted(fields & MINUTE))
        notes.append("盘中因子只接受 48 个有效五分钟时点，日内波动按各柱开收比计算，不含隔夜跳空。")
    if fields & FLOW:
        bars = exact(money_flow(db, first, last), sorted(fields & FLOW))
        notes.append("资金流仅在首次可见的收盘后决策日使用。超过七天的迟到记录舍弃。")
    if fields & INDUSTRY:
        bars = lagged(bars, classifications(db, first, last), ["sector"], "as_of_date", 7)
        notes.append("行业采用当时已经采集的东财一级分类，最长沿用七天。")
    if fields & REPORT:
        data = accounts(db, first, last)
        for category, features in (
            ("balance", {"current_assets", "current_debt"}),
            ("cashflow", {"operating_in", "operating_out"}),
        ):
            names = sorted(fields & features)
            if names:
                bars = lagged(
                    bars,
                    data.filter(pl.col("statement_type") == category),
                    names,
                    "announce_date",
                    180,
                )
        notes.append(
            "同一表内两项需同报告期、同一观测批次的原始合并财报。按公告、发布、可用、观测与采集的最晚日期启用，公告后沿用不超过 180 天。"
        )
    return bars
