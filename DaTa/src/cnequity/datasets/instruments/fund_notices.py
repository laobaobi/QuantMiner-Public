# QuantMiner public edition: modified from CNEquity 0.29.0. See DaTa/NOTICE.
"""Reviewed exchange notices, keyed by symbol AND listing to avoid code reuse."""

from collections.abc import Callable
from datetime import date

import polars as pl

# Symbol, listing, announcement page date, first non-listed date, exchange evidence.
REMOVALS: tuple = ()


def apply_removals(
    frame: pl.DataFrame,
    day: date,
    *,
    sessions: Callable[[dict[str, date]], dict[str, date]],
) -> pl.DataFrame:
    """Resolve the last session lazily, only for an active matching listing."""
    if not {"symbol", "list_date", "delist_date", "asset_type"} <= set(frame.columns):
        return frame
    for symbol, listed, published, removal, url in REMOVALS:
        if day < max(published, removal):
            continue
        match = (
            (pl.col("symbol") == symbol)
            & (pl.col("list_date") == listed)
            & pl.col("asset_type").is_in(["etf", "lof"])
        )
        existing = frame.filter(match)
        if existing.is_empty():
            continue
        last = sessions({symbol: removal}).get(symbol)
        if last is None or not listed <= last < removal:
            raise ValueError(f"Missing session for {url}")
        if existing.filter(pl.col("delist_date") != last).height:
            raise ValueError(f"Conflicting delisting date for {url}")
        frame = frame.with_columns(
            pl.when(match).then(pl.lit(last)).otherwise(pl.col("delist_date")).alias("delist_date")
        )
    return frame
