# QuantMiner public edition: modified from CNEquity 0.29.0. See DaTa/NOTICE.
"""Bounded maintenance of known SH/SZ delistings inside the normal daily sync.

The instruments step already does the incremental Sina directory discovery.
This opt-in adds a complete Baostock identity observation when due, then
classifies only events missing from the initialized lake. Never infer a
removal from a trading gap. Never rewrite the lake's bars or instruments.
"""

from __future__ import annotations

import io
import math
import os
import subprocess
import sys
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta
from pathlib import Path
from time import monotonic
from uuid import uuid4
from zoneinfo import ZoneInfo

import polars as pl

from cnequity.domain.symbols import is_all_a_symbol, is_etf_symbol
from cnequity.query.reader import load
from cnequity.steps import delisted
from cnequity.storage.delisting_evidence import identity_payload

_SH = ZoneInfo("Asia/Shanghai")
_RECHECK_DAYS = 7
_DIRECTORY_SECONDS = 180
_EVENT_SECONDS = 60
_MAX_EVENTS = 8


def _collect(path, symbol, first, day):
    """Collector subprocess. Only the parent owns any publication."""
    from cnequity.config import load_config
    from cnequity.datasets.daily_bars.sina import fetch_daily_bars_sina
    from cnequity.datasets.instruments.baostock import fetch_instrument_basics

    cfg = load_config(Path(path))
    if symbol == "directory":
        return fetch_instrument_basics(config=cfg)
    return delisted._run_sina_with_retry(
        lambda: fetch_daily_bars_sina(
            symbol, start=date.fromisoformat(first), end=date.fromisoformat(day), config=cfg
        ),
        symbol=symbol,
        operation_name="daily terminal verification",
        config=cfg,
        request_managed=True,
    )


def _capture(cfg, symbol, first, day, seconds):
    env = dict(os.environ, CNE_RATE_LIMIT_ROOT=str(cfg.rate_limit_root))
    env.pop("CNE_DAILY_DELISTINGS_FROM", None)
    env.pop("CNE_DAILY_PAYMENTS_FROM", None)
    try:
        child = subprocess.run(
            [
                sys.executable,
                "-m",
                "cnequity.steps.daily_delistings",
                str(cfg.config_path),
                symbol,
                str(first),
                str(day),
            ],
            timeout=seconds,
            env=env,
            check=True,
            capture_output=True,
        )
    except subprocess.TimeoutExpired:
        return None, "timeout"
    except subprocess.CalledProcessError:
        return None, "source_error"
    try:
        return pl.read_ipc(io.BytesIO(child.stdout)), None
    except (pl.exceptions.PolarsError, OSError, ValueError):
        return None, "invalid_result"


def _eligible(symbol):
    if not isinstance(symbol, str):
        return False
    code, _, exchange = symbol.partition(".")
    return (
        exchange in ("SH", "SZ")
        and code.isascii()
        and (is_all_a_symbol(code, exchange) or is_etf_symbol(code, exchange))
    )


def _validate_directory(basics, previous, instruments, day):
    """Reject incomplete observations, including silent truncation during vendor paging."""
    required = {"symbol", "list_date", "delist_date", "asset_type"}
    if (
        basics.is_empty()
        or not required.issubset(basics.columns)
        or basics.schema["list_date"] != pl.Date
        or basics.schema["delist_date"] != pl.Date
    ):
        return None
    names = set(basics["symbol"])
    if None in names or len(names) != basics.height:
        return None
    listed = {
        row["symbol"]
        for row in instruments.iter_rows(named=True)
        if row["asset_type"] == "stock" and row["delist_date"] is None and _eligible(row["symbol"])
    }
    if not listed or len(names & listed) < 0.95 * len(listed):
        return None
    before = previous["delisted_symbols"]
    listings = previous.get("listing_dates", {})
    rename = delisted.renamed_symbols()
    removed = {}
    for symbol, ipo, out in basics.select("symbol", "list_date", "delist_date").iter_rows():
        if out is None or not _eligible(symbol) or symbol in rename:
            continue
        if not ipo or not ipo < out <= day:
            return None
        if symbol in before and (
            str(out) != before[symbol] or listings.get(symbol, str(ipo)) != str(ipo)
        ):
            return None
        removed[symbol] = out
    if not before.keys() <= removed.keys() or len(removed) - len(before) > 50:
        return None
    return basics.filter(pl.col("symbol").is_in(sorted(removed)))


def _event(symbol, ipo, removal, remote, local):
    """Verify the actual classification window, not the length of old backfills."""
    if remote.is_empty() or local.is_empty():
        return None
    if not {"symbol", "trade_date", "close", "volume"}.issubset(remote.columns):
        return None
    if (
        set(remote["symbol"]) != {symbol}
        or remote["trade_date"].n_unique() != remote.height
        or remote["trade_date"].null_count()
        or remote["volume"].null_count()
        or remote.schema["trade_date"] != pl.Date
    ):
        return None
    traded = remote.filter(pl.col("volume") > 0).sort("trade_date")
    observed = local.filter(pl.col("volume") > 0).sort("trade_date")
    if traded.is_empty() or observed.is_empty() or traded["close"].null_count():
        return None
    first, last = traded["trade_date"][0], traded["trade_date"][-1]
    if (
        not ipo <= first <= last < removal
        or observed["trade_date"][0] < ipo
        or traded.filter(~pl.col("close").is_finite() | (pl.col("close") <= 0)).height
    ):
        return None
    # The provider and the lake can start in different years. A missing
    # session or a different close within the ending window is material.
    tail = traded.tail(delisted._FINAL_WINDOW)
    stored = observed.tail(delisted._FINAL_WINDOW)
    if not tail["trade_date"].equals(stored["trade_date"]) or stored["close"].null_count():
        return None
    if any(
        not math.isclose(a, b, abs_tol=1e-6)
        for a, b in zip(tail["close"], stored["close"], strict=True)
    ):
        return None
    return {
        "symbol": symbol,
        "first_trade_date": first,
        "last_trade_date": last,
        **delisted.classify_ending(traded),
    }


def _same_identities(published, claims):
    """A truncated working file cannot authorize dropping published identities."""
    held = published.filter(pl.col("source") == "baostock")
    expected = claims.get("delisted_symbols", {})
    listings = claims.get("listing_dates", {})
    if not expected or not isinstance(expected, dict) or not isinstance(listings, dict):
        return False
    return held.height == len(expected) and all(
        symbol in expected
        and str(out) == expected[symbol]
        and (str(ipo) if ipo else None) == listings.get(symbol)
        for symbol, ipo, out in held.select("symbol", "list_date", "delist_date").iter_rows()
    )


def _events(cfg, first, day, instruments, evidence, report):
    """A retry reads the published set difference, including unfilled older batches."""
    existing = set(load("delisting_events", config=cfg)["symbol"])
    exclude = existing | delisted.renamed_symbols()
    predecessors = (
        set(instruments["prev_symbol"].drop_nulls())
        if "prev_symbol" in instruments.columns
        else set()
    )
    candidates = {}
    for row in evidence.filter(pl.col("source") == "baostock").iter_rows(named=True):
        symbol, out = row["symbol"], row["delist_date"]
        if (
            row["status"] != "delisted"
            or not out
            or not first <= out <= day
            or not _eligible(symbol)
        ):
            continue
        if symbol not in exclude:
            candidates[symbol] = (row["list_date"], out)
    report["missing_events"] = len(candidates)
    report["pending_events"] = len(candidates)
    if not candidates or not cfg.sources.get("sina", True):
        return
    ordered = sorted(candidates)
    offset = day.toordinal() % len(ordered)
    batch = (ordered[offset:] + ordered[:offset])[:_MAX_EVENTS]
    quotes = load("daily_bars", symbols=batch, start=first, end=day, config=cfg)
    metadata = {
        r["symbol"]: r for r in instruments.iter_rows(named=True) if r["symbol"] in candidates
    }
    events = []
    deadline = monotonic() + _EVENT_SECONDS
    for symbol in batch:
        left = deadline - monotonic()
        if left < 1:
            break
        ipo, removal = candidates[symbol]
        own = metadata.get(symbol)
        if (
            symbol in predecessors
            or not ipo
            or not own
            or own["list_date"] != ipo
            or not own["delist_date"]
            or not ipo <= own["delist_date"] <= removal
        ):
            report["conflicts"] += 1
            continue
        report["attempted_events"] += 1
        remote, reason = _capture(cfg, symbol, max(ipo, first), day, min(left, 25))
        if reason:
            report["source_failures"] += 1
            continue
        item = _event(symbol, ipo, removal, remote, quotes.filter(pl.col("symbol") == symbol))
        if item is None or item["last_trade_date"] > own["delist_date"]:
            report["conflicts"] += 1
            continue
        events.append(item)
    if events:
        run = f"daily-delistings-{day}-{uuid4().hex[:12]}"
        delisted.write_delisting_events(cfg, run, events)
        held = load("delisting_events", config=cfg)
        if not existing.union(e["symbol"] for e in events) <= set(held["symbol"]):
            raise RuntimeError("Incomplete delisting event publication")
        report["added_events"] = len(events)
        report["pending_events"] -= len(events)


def refresh_delistings(cfg, first: date, day: date) -> dict:
    """Run inside the daily writer lane. Provider failures remain visible and retryable."""
    report = {
        "status": "pending",
        "directory": "missing_baseline",
        "observed": None,
        "missing_events": 0,
        "attempted_events": 0,
        "added_events": 0,
        "pending_events": 0,
        "conflicts": 0,
        "source_failures": 0,
        "identities": None,
        "discovery_pending": None,
    }
    prior = identity_payload(cfg)
    if not prior or not prior.get("delisted_symbols") or not cfg.config_path:
        return report
    if cfg.ingest_universe != "all_a_sh_sz" or cfg.tdx_allow_mock or first > day:
        report["directory"] = "out_of_scope"
        return report
    try:
        observed = datetime.fromisoformat(prior["observed_at"])
        if observed.tzinfo is None:
            return report
        last = observed.astimezone(_SH).date()
    except (KeyError, TypeError, ValueError):
        return report
    if last > day:
        report["directory"] = "out_of_scope"
        return report
    evidence = load("delisting_evidence", config=cfg)
    if not _same_identities(evidence, prior):
        report["directory"] = "unconfirmed"
        return report
    report.update(identities=len(prior["delisted_symbols"]), observed=str(last))
    report["discovery_pending"] = len(delisted.pending_codes(cfg))
    instruments = load("instruments", config=cfg)
    if not cfg.sources.get("baostock", False):
        report["directory"] = "disabled"
    elif day < last + timedelta(days=_RECHECK_DAYS):
        report["directory"] = "not_due"
    else:
        basics, error = _capture(cfg, "directory", first, day, _DIRECTORY_SECONDS)
        if error:
            report["directory"] = error
        else:
            rows = _validate_directory(basics, prior, instruments, day)
            if rows is None:
                report["directory"] = "guarded"
            else:
                delisted.write_delisted_identity_evidence(cfg, rows)
                evidence = load("delisting_evidence", config=cfg)
                if not _same_identities(evidence, identity_payload(cfg) or {}):
                    raise RuntimeError("New delisting observation not published in full")
                report.update(directory="checked", identities=rows.height, observed=str(day))
    _events(cfg, first, day, instruments, evidence, report)
    if (
        not report["pending_events"]
        and not report["discovery_pending"]
        and cfg.sources.get("sina", True)
        and report["directory"] in {"not_due", "checked"}
    ):
        report["status"] = "current"
    return report


if __name__ == "__main__":
    with redirect_stdout(sys.stderr):
        frame = _collect(*sys.argv[1:])
    frame.write_ipc(sys.stdout.buffer)
