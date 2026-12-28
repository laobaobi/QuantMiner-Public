"""Optional gross-return price for ETF research. No cash is posted here.

DaTa publishes unit-adjusted fund prices. Reinvest at the first traded close
on or after the ex-date. For each symbol the index starts at its first traded
unit-adjusted close in the loaded window, including warm-up. No backward
normalization. Execution continues to use raw prices and the original factor.
"""

from collections import defaultdict
from math import isfinite

import polars as pl
from cnequity.domain.action_sessions import effective_session

from quantminer.fund_terms import after_split

STEP_TOLERANCE = 5e-4
KEY = ["symbol", "trade_date"]


def terms(db, first, last):
    return db.sql(
        """select c.* from corporate_actions c join instruments i using(symbol)
           semi join scope using(symbol)
           where i.asset_type='etf' and c.ex_date between ? and ?
           order by symbol,ex_date,action_type""",
        params=[first, last],
    ).pl()


def _events(actions, sessions):
    """Validate on the first available quote, never change any preceding row."""
    if actions.is_empty():
        return {}, 0
    mapped = effective_session(actions, sessions)
    pending = mapped["effective_session"].null_count()
    grouped = defaultdict(list)
    for row in mapped.drop_nulls("effective_session").iter_rows(named=True):
        grouped[row["symbol"], row["effective_session"]].append(row)
    return grouped, pending


def _conversion(code, day, events):
    kinds = {r["action_type"] for r in events}
    if len(kinds) != len(events) or not kinds <= {"cash_dividend", "unit_split"}:
        raise ValueError(f"{day} {code} 同期基金权益重复或类型不支持，暂停含息研究")
    units, cash, stated = 1.0, 0.0, None
    if events:
        after_split(day, code, events)
    for row in events:
        if row["action_type"] == "unit_split":
            units = row.get("split_factor") or 0
            if units <= 0 or not isfinite(units) or row.get("cash_dividend"):
                raise ValueError(f"{day} {code} 份额折算无效")
        else:
            stated = row["ex_date"]
            cash = row.get("cash_dividend") or 0
            if cash <= 0 or not isfinite(cash) or (row.get("split_factor") or 1) != 1:
                raise ValueError(f"{day} {code} 每份现金分红无效")
    return units, cash, stated


def gross_prices(bars, actions, first_day):
    """Return a new frame plus an auditable record of each applied step.

    In a mixed run, work only on fund rows. A split is already included in
    the source factor. At a reviewed simultaneous conversion the cash rate
    is per new unit. Do not apply the split twice.
    """
    funds = (
        bars.select(*KEY, "close", "volume", "factor", "adj_close", "asset_type")
        .with_row_index("_row")
        .filter(pl.col("asset_type") == "etf")
        .sort(KEY)
    )
    sessions = funds.filter(pl.col("volume") > 0).with_columns(
        pl.col("factor").shift().over("symbol").alias("_last_factor"),
        pl.col("adj_close").shift().over("symbol").alias("_prior"),
    )
    groups, pending = _events(actions, sessions)
    # Inspect every event and every non-constant factor, including vendor
    # corrections without evidence. Never layer gross cash over a gross series.
    changes = sessions.filter(
        pl.col("_last_factor").is_not_null()
        & ((pl.col("factor") / pl.col("_last_factor") - 1).abs() > 1e-10)
    ).select(KEY)
    if groups:
        keys = pl.DataFrame(
            list(groups), schema={"symbol": pl.String, "trade_date": pl.Date}, orient="row"
        )
        changes = pl.concat([changes, keys]).unique()
    quoted = sessions.join(changes, on=KEY, how="semi").sort(KEY)
    steps = []
    anchored = 0
    for r in quoted.iter_rows(named=True):
        code, day = r["symbol"], r["trade_date"]
        events = groups.get((code, day), [])
        if r["_prior"] is None:
            # No earlier traded price inside the window. Exclude all
            # distributions before the index base, including pre-list splits.
            anchored += len(events)
            continue
        units, cash, stated = _conversion(code, day, events)
        ratio = r["factor"] / r["_last_factor"]
        # The vendor reports some splits to six decimals. Cash alone should
        # not move a unit factor at all, even when the payout is below 5 bp.
        tolerance = 1e-10 if cash and units == 1 else STEP_TOLERANCE
        if not isfinite(ratio) or abs(ratio / units - 1) > tolerance:
            raise ValueError(f"{day} {code} 基金复权变动与份额记录不符，无法排除重复计息")
        if not cash:
            continue
        uplift = 1 + cash / r["close"]
        base = r["adj_close"] / r["_prior"]
        if not isfinite(base * uplift) or base <= 0 or uplift <= 1:
            raise ValueError(f"{day} {code} 含息收益基数异常")
        steps.append(
            {
                "symbol": code,
                "trade_date": day,
                "ex_date": str(stated),
                "unit_factor": units,
                "cash_per_unit": cash,
                "close": r["close"],
                "uplift": uplift,
                "unit_return": base - 1,
                "gross_return": base * uplift - 1,
                "warmup": day < first_day,
            }
        )
    info = {
        "basis": "gross",
        "pending": pending,
        "anchor_excluded": anchored,
        "securities": len({r["symbol"] for r in steps}),
        "warmup": sum(r["warmup"] for r in steps),
        "count": len(steps),
        "events": [{**r, "trade_date": str(r["trade_date"])} for r in steps],
    }
    if not steps:
        return bars, info
    scale = (
        pl.DataFrame(steps)
        .select(*KEY, "uplift")
        .sort(KEY)
        .with_columns(pl.col("uplift").cum_prod().over("symbol"))
    )
    scaled = (
        funds.join_asof(
            scale, by="symbol", on="trade_date", strategy="backward", check_sortedness=False
        )
        .filter(pl.col("uplift").is_not_null())
        .select("_row", (pl.col("adj_close") * pl.col("uplift")).alias("_scaled"))
    )
    if not scaled["_scaled"].is_finite().fill_null(True).all():
        raise ValueError("基金含息序列超过计算范围")
    signal = bars["adj_close"].clone().scatter(scaled["_row"], scaled["_scaled"])
    return bars.with_columns(signal), info
