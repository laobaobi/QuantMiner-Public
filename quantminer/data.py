"""Research boundary. CNEquity owns the lake, revisions and PIT rules."""

import os
import re
from datetime import date
from pathlib import Path

from cnequity.query import load

CONFIG = Path(__file__).resolve().parents[1] / "configs/cnequity.toml"
EXCHANGES = {"SSE": "SH", "SZSE": "SZ", "BSE": "BJ"}


def canonical(value: str) -> str:
    code, _, suffix = value.strip().upper().partition(".")
    suffix = EXCHANGES.get(suffix, suffix)
    if not re.fullmatch("[0-9]{6}", code) or suffix not in EXCHANGES.values():
        raise ValueError(f"Invalid security: {value}")
    return f"{code}.{suffix}"


def dataset(name, **options):
    return load(name, config=os.getenv("CNE_CONFIG", str(CONFIG)), **options)


def get_bars(
    symbols: str | list[str],
    interval: str,
    start: str | date,
    end: str | date,
    *,
    version: str | None = None,
    price: str = "raw",
    as_of: str | date | None = None,
    partial: bool = False,
    knowledge: str = "auto",
):
    """Read only released bars. Use dataset() explicitly for native DaTa diagnostics."""
    from quantminer.series import SeriesQuery, prices
    from quantminer.versions import manifest

    if isinstance(symbols, str):
        symbols = [symbols]
    q = SeriesQuery(
        symbols=symbols,
        interval=interval,
        start=start,
        end=end,
        version=version,
        price=price,
        knowledge=knowledge,
        as_of=as_of,
        partial=partial,
    )
    doc = manifest(q.version)
    if str(q.as_of or q.end) > doc["content"]["as_of"]:
        raise ValueError("研究版本没有覆盖查询截止日")
    pinned = q.model_copy(update={"as_of": q.as_of or q.end, "version": doc["version"]})
    return prices(pinned, q.knowledge == "observed")[0]
