# QuantMiner public edition: modified from CNEquity 0.29.0. See DaTa/NOTICE.
"""Archive a finite missing-event scope for 'repair payment-dates --receipts'.

No staged files or publication. Prices and corporate action terms are read from
the pinned lake; the separate output root contains just the evidence.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import httpx
import polars as pl

from cnequity.datasets.corporate_actions import baostock
from cnequity.datasets.corporate_actions.exchange_funds import repair_sse_fund_payment_notices
from cnequity.datasets.payment_dates.cninfo import repair_cninfo_payment_notices
from cnequity.datasets.payment_dates.cninfo_funds import repair_fund_payment_notices
from cnequity.datasets.payment_dates.fundf10 import capture_fund
from cnequity.steps.payment_receipts import pending
from cnequity.storage.raw_archive import RawArchiveError, verify_raw_archive
from cnequity.storage.read_context import ReadContext


def _collect_stock(config, years, start, end, tag):
    """Use the live per-year endpoint with native leases and one login at a time."""
    scope = f"payment-dates:live:{tag}"
    archive = baostock._configured_archive(
        config, "corporate_actions", run_id=tag, request_scope=scope
    )
    if not archive:
        raise ValueError("Stock receipts require raw archival")
    metrics = {"network_requests": 0}
    complete = set()
    diagnostics = []

    def fetch(bs, symbol, a, b):
        for year in sorted(years[symbol]):
            if (symbol, year) in complete:
                continue
            try:
                result = baostock._fetch_one_corporate_actions(
                    bs,
                    symbol,
                    a,
                    b,
                    config=config,
                    archive=archive,
                    run_id=tag,
                    request_scope=scope,
                    years={year},
                    metrics=metrics,
                    diagnostics=diagnostics,
                )
            except RawArchiveError as exc:
                # A transport reset can return a Result without a single wire
                # byte. Require a new query; a storage failure is always fatal.
                if (
                    str(exc)
                    != f"Baostock corporate_actions {symbol}/{year}: response has no exact wire bytes"
                ):
                    raise
                return None
            if result is None:
                return None
            complete.add((symbol, year))
        return []

    _, failed = baostock.fetch_per_symbol(
        sorted(years),
        start,
        end,
        fetch,
        config=config,
        request_managed=True,
        label="payment receipts",
    )
    if complete:
        verify_raw_archive(config, "corporate_actions", tag, source="baostock", request_scope=scope)
    if failed or len(complete) != sum(map(len, years.values())):
        raise RuntimeError(f"Incomplete capture, original receipts retained. Failed: {failed[:10]}")
    return {**metrics, "stock_years": len(complete), "source_conflicts": len(diagnostics)}


def _collect_notices(config, stocks, funds, tag):
    """Reuse the original parsers but keep the receipts without calling a staging writer."""

    def evidence_only(_config, _run, _dataset, _rows, *, raw_archive_evidence, **kwargs):
        if not raw_archive_evidence:
            raise RawArchiveError("Issuer notice capture has no original bytes")

    metrics = {"network_requests": 0}
    if not stocks.is_empty():
        repair_cninfo_payment_notices(
            config, tag, stocks, stage=evidence_only, metrics=metrics, archive_dated_codes=True
        )
    if not funds.is_empty():
        matched, diagnostics = repair_sse_fund_payment_notices(
            config, tag, funds, stage=evidence_only, metrics=metrics
        )
        exclude = {(s, str(d)) for s, d in matched}
        exclude.update(
            (r["symbol"], r["ex_date"])
            for r in diagnostics
            if r["reason"] == "sse_fund_correction_chain_requires_review"
        )
        remaining = funds.filter(
            pl.Series(
                [
                    (s, str(d)) not in exclude
                    for s, d in funds.select("symbol", "ex_date").iter_rows()
                ]
            )
        )
        if not remaining.is_empty():
            repair_fund_payment_notices(
                config, tag, remaining, stage=evidence_only, metrics=metrics, full_search=True
            )
    return metrics


def capture(config, *, symbols, start, end, destination, issuer_only=False, apply=False):
    directory = Path(destination).resolve()
    if directory.is_relative_to(config.data_root.resolve()):
        raise ValueError("Use a dedicated capture root outside the live lake")
    if directory.exists() and (not directory.is_dir() or any(directory.iterdir())):
        raise ValueError("Use a new, empty capture root. Keep earlier evidence for --receipts")
    rev = dict(ReadContext.capture(config, ["corporate_actions"], {}).revisions)
    rows, listed = pending(config, symbols, start, end, rev)
    funds = rows.filter(pl.col("symbol").is_in(listed))
    stocks = rows.filter(~pl.col("symbol").is_in(listed))
    years = defaultdict(set)
    for sym, day in stocks.select("symbol", "ex_date").iter_rows():
        years[sym].add(day.year)
    report = {
        "capture": str(directory),
        "input_revisions": rev,
        "requested_events": rows.height,
        "stock_years": sum(map(len, years.values())),
        "funds": funds["symbol"].n_unique(),
        "issuer_only": issuer_only,
        "published": False,
        "captured": False,
    }
    if not apply or rows.is_empty():
        return report
    cfg = replace(config, data_root=directory)
    if cfg.rate_limit_root != config.rate_limit_root:
        raise ValueError(
            "Set CNE_RATE_LIMIT_ROOT to the shared rate-limit directory before capture"
        )
    if not cfg.should_archive_raw("corporate_actions") or not cfg.raw_archive_enabled:
        raise ValueError("Raw corporate action capture must be enabled")
    required = set()
    if issuer_only:
        required.add("cninfo")
        if any(s.endswith(".SH") for s in funds["symbol"]):
            required.add("exchange")
    else:
        if years:
            required.add("baostock")
        if not funds.is_empty():
            required.add("eastmoney")
    if any(not cfg.sources.get(src, False) for src in required):
        raise ValueError("One or more requested sources are disabled")
    tag = "payment-evidence-" + uuid4().hex
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if issuer_only:
        report["metrics"] = _collect_notices(cfg, stocks, funds, tag)
    else:
        if not funds.is_empty():
            with httpx.Client(timeout=20, trust_env=False) as client:
                for symbol in sorted(set(funds["symbol"])):
                    capture_fund(client, cfg, symbol, tag)
        if years:
            report["stock_metrics"] = _collect_stock(cfg, years, start, end, tag)
    report.update(run_id=tag, captured=True)
    return report
