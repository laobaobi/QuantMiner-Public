"""One exchange calendar, no resampling across the intraday recess or sessions."""

import polars as pl

CALENDAR = {"1w": "1w", "1mo": "1mo", "1q": "3mo", "1y": "1y"}


def _prices():
    return [
        pl.col("open").first(),
        pl.col("high").max(),
        pl.col("low").min(),
        pl.col("close").last(),
        pl.when(pl.col("volume").is_not_null().all()).then(pl.col("volume").sum()).alias("volume"),
        pl.when(pl.col("amount").is_not_null().all()).then(pl.col("amount").sum()).alias("amount"),
        pl.len().alias("observations"),
    ]


def _intraday(frame, interval):
    width = int(interval[:-1])
    end = pl.col("bar_end")
    minute = end.dt.hour().cast(pl.Int32) * 60 + end.dt.minute().cast(pl.Int32)
    session_open = (
        pl.when(minute.is_between(575, 690))
        .then(570)
        .when(minute.is_between(785, 900))
        .then(780)
        .otherwise(None)
    )
    offset = minute - session_open
    invalid = (
        offset.is_null()
        | (offset % 5 != 0)
        | (end.dt.date() != pl.col("trade_date"))
        | (end.dt.second() != 0)
        | (end.dt.microsecond() != 0)
    )
    if frame.filter(invalid.fill_null(True)).height:
        raise ValueError("出现盘外或未对齐的五分钟记录，拒绝跨时段拼接")
    stamp = session_open + ((offset + width - 1) // width) * width
    rows = frame.with_columns(
        (pl.col("trade_date").cast(pl.Datetime) + pl.duration(minutes=stamp)).alias("bucket")
    )
    return (
        rows.group_by("symbol", "trade_date", "bucket", maintain_order=True)
        .agg(*_prices(), pl.col("bar_end").last().alias("last_observed"))
        .rename({"bucket": "bar_end"})
        .with_columns(pl.lit(width // 5, dtype=pl.UInt32).alias("expected"))
        .with_columns((pl.col("observations") == pl.col("expected")).alias("complete"))
    )


def _calendar(frame, interval, sessions, end):
    unit = CALENDAR[interval]
    by = pl.col("trade_date").dt.truncate(unit).alias("_period")
    source = frame.with_columns(by)
    schedule = sessions.with_columns(by)
    if source.join(schedule, on=["trade_date", "_period"], how="anti").height:
        raise ValueError("行情日期不在已发布的交易日历中")
    bounds = (
        schedule.group_by("_period")
        .agg(pl.len().alias("expected"))
        .with_columns((pl.col("_period").dt.offset_by(unit) - pl.duration(days=1)).alias("_last"))
    )
    # Be conservative about periods ending in holidays. We never infer closure
    # from unpublished sessions. A complete query must reach the final weekday.
    weekday = pl.col("_last").dt.weekday().cast(pl.Int32)
    boundary = pl.col("_last") - pl.duration(days=(weekday - 5).clip(lower_bound=0))
    return (
        source.group_by("symbol", "_period", maintain_order=True)
        .agg(
            pl.col("trade_date").last(),
            pl.col("trade_date").first().alias("first_observed"),
            *_prices(),
        )
        .join(bounds, on="_period", how="left", validate="m:1")
        .with_columns(
            ((pl.col("observations") == pl.col("expected")) & (boundary <= end)).alias("complete")
        )
        .drop("_period", "_last")
    )


def aggregate(frame, interval, sessions=None, partial=False, *, through=None):
    """Aggregate sorted, unique 5m endpoints or raw daily rows, preserving turnover."""
    timed = interval in ("15m", "30m", "60m")
    sort = ["symbol", "trade_date"] + (["bar_end"] if timed else [])
    if not timed and (interval not in CALENDAR or sessions is None or through is None):
        raise ValueError("日线聚合需要交易日历与截止日期")
    if frame.select(sort).is_duplicated().any():
        raise ValueError("不能聚合重复行情")
    frame = frame.sort(sort)
    bars = _intraday(frame, interval) if timed else _calendar(frame, interval, sessions, through)
    if not partial:
        bars = bars.filter(pl.col("complete"))
    return bars.sort(sort)
