# QuantMiner public edition: modified from CNEquity 0.29.0. See DaTa/NOTICE.
"""Bounded, date-only branch of 'repair payment-dates'. No network in preview or publication."""

from __future__ import annotations

import hashlib
import json
import os
from collections import Counter, defaultdict
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import uuid4

import polars as pl

from cnequity.datasets.payment_dates.receipts import DATASET, choose, read_receipts
from cnequity.domain.symbols import is_all_a_symbol, is_etf_symbol, parse_symbol
from cnequity.query.reader import load
from cnequity.steps.payment_dates import match_payment_dates
from cnequity.storage.lake_write import planned_on
from cnequity.storage.read_context import ReadContext, revision_store
from cnequity.storage.repairs.publish import publish_staged

_INPUTS = (DATASET, "instruments", "trading_calendar")
_KEY = ["symbol", "ex_date", "action_type"]
_PAYMENT = ["payment_date", "payment_source"]


def _digest(obj) -> str:
    blob = json.dumps(
        obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str, allow_nan=False
    )
    return hashlib.sha256(blob.encode()).hexdigest()


def pending(config, symbols: list[str], start: date, end: date, revisions):
    if not symbols or start is None or end is None or start > end:
        raise ValueError("Payment dates require explicit symbols and a valid period")
    funds = set()
    for symbol in symbols:
        s = parse_symbol(symbol)
        if s.exchange not in ("SH", "SZ") or symbol != f"{s.code}.{s.exchange}":
            raise ValueError(f"Not a canonical SH/SZ symbol: {symbol}")
        if is_etf_symbol(s.code, s.exchange):
            funds.add(symbol)
        elif not is_all_a_symbol(s.code, s.exchange):
            raise ValueError(f"Not an A-share or listed fund: {symbol}")
    raw = load(DATASET, config=config, start=start, end=end, revision_map=revisions)
    rows = raw.filter(
        pl.col("symbol").is_in(symbols)
        & (pl.col("action_type") == "cash_dividend")
        & (pl.col("cash_dividend") > 0)
    )
    if rows.select(_KEY).is_duplicated().any():
        raise ValueError("Duplicate event in the curated ledger")
    return rows.filter(pl.col("payment_date").is_null() & pl.col("payment_source").is_null()).sort(
        _KEY
    ), funds


def _approved(rows, accepted):
    """Use the native amount matcher. Re-attach only its two date fields to the original row."""
    if not accepted:
        return rows.head(0)
    # Wire receipts have no URL and older events can lack optional columns.
    # Infer only the fields used by the native matcher. Keep provenance in the plan.
    terms = [*_KEY, *_PAYMENT, "cash_dividend", "bonus_ratio", "transfer_ratio"]
    proposals = pl.from_dicts(accepted, schema=terms, infer_schema_length=None)
    selected = rows.join(proposals.select(_KEY), on=_KEY, how="semi").sort(_KEY)
    matched, unresolved = match_payment_dates(selected.select(terms), proposals)
    if unresolved or matched.height != len(accepted) or selected.height != len(accepted):
        raise ValueError("Date-only plan rejected by the native economic terms check")
    exact = selected.drop(_PAYMENT).join(matched.select(*_KEY, *_PAYMENT), on=_KEY, validate="1:1")
    exact = exact.select(selected.columns).cast(selected.schema).sort(_KEY)
    if not exact.drop(_PAYMENT).equals(selected.drop(_PAYMENT)):
        raise ValueError("Payment repair changed a non-payment field")
    return exact


def _decide(rows, funds, book, calendar, instruments):
    identities = {item["symbol"]: item for item in instruments.iter_rows(named=True)}
    accepted, issues = [], []
    providers = Counter()
    for old in rows.iter_rows(named=True):
        sym, day = old["symbol"], old["ex_date"]
        ins = identities.get(sym)
        if not ins or ins["asset_type"] != ("etf" if sym in funds else "stock"):
            reason = "instrument_not_confirmed"
        elif (ins["list_date"] and day < ins["list_date"]) or (
            ins["delist_date"] and day > ins["delist_date"]
        ):
            reason = "outside_listing_window"
        elif any(
            (old.get(k) or 0) != 0 for k in ("bonus_ratio", "transfer_ratio", "allotment_ratio")
        ) or old.get("split_factor") not in (None, 1):
            reason = "mixed_economic_terms"
        else:
            item, reason = choose(book, old, calendar)
            if (
                item
                and not ins["list_date"]
                and not item["payment_source"].startswith(("issuer_notice:", "fund_notice:"))
            ):
                reason = "listing_unconfirmed_requires_notice"
            if not reason:
                accepted.append(item)
                providers[item["payment_source"].split(":")[0]] += 1
                continue
        issues.append({"symbol": sym, "ex_date": str(day), "reason": reason})
    result = _approved(rows, accepted)
    return result, dict(providers), accepted, issues


def repair_from_receipts(
    config, *, symbols, start, end, roots, expected=None, apply=False, details=False
):
    """A new revision requires a byte-for-byte repeat of the reviewed plan."""
    roots = sorted({Path(root).resolve(strict=True) for root in roots})
    if not roots or any(not path.is_dir() for path in roots):
        raise ValueError("At least one native receipt directory is required")
    if apply and not expected:
        raise ValueError("Preview first and supply --expect-plan with its plan_sha256")
    with planned_on(config):
        context = ReadContext.capture(config, _INPUTS, {})
        rev = dict(context.revisions)
        rows, funds = pending(config, symbols, start, end, rev)
        instruments = load("instruments", config=config, revision_map=rev)
        calendar = load("trading_calendar", config=config, revision_map=rev)
        sessions = set(calendar.filter(pl.col("is_trading"))["trade_date"])
        targets = defaultdict(set)
        for sym, day in rows.select("symbol", "ex_date").iter_rows():
            targets[sym].add(day)
        book = read_receipts(roots, targets, funds)
        updates, providers, approved, issues = _decide(rows, funds, book, sessions, instruments)
        paths = [os.path.relpath(root, config.data_root) for root in roots]
        plan = {
            "schema": 1,
            "start": str(start),
            "end": str(end),
            "symbols": sorted(set(symbols)),
            "input_revisions": rev,
            "events_sha256": _digest(rows.to_dicts()),
            "sources_sha256": _digest(sorted(book.digests)),
            "roots": paths,
            "approved": approved,
            "unresolved": issues,
        }
        digest = _digest(plan)
        report = {
            "applied": False,
            "plan_sha256": digest,
            "start": str(start),
            "end": str(end),
            "input_revisions": rev,
            "requested_events": rows.height,
            "matched_events": updates.height,
            "receipts": len(book.digests),
            "ignored_archives": book.ignored,
            "empty_stock_receipts": book.empty_pages,
            "by_source": providers,
            "unresolved_events": len(issues),
            "reasons": dict(Counter(item["reason"] for item in issues)),
            "network_requests": 0,
        }
        if details:
            report["plan"] = plan
        if not apply:
            return report
        if expected != digest:
            raise ValueError("Payment plan changed. Inspect a new preview before applying")
        if updates.is_empty():
            return report
        if dict(ReadContext.capture(config, _INPUTS, {}).revisions) != rev:
            raise ValueError("Inputs changed while validating receipts")
        run_id = f"payment-evidence-{datetime.now(UTC):%Y%m%dT%H%M%SZ}-{uuid4().hex[:8]}"
        proof = config.meta_root / "payment_date_repairs" / f"{run_id}.json"
        proof.parent.mkdir(parents=True, exist_ok=True)
        # This is the immutable, pre-commit *input* plan. The publication audit
        # and actual revision, not the mere existence of this file, prove success.
        with proof.open("x", encoding="utf-8") as f:
            json.dump(
                plan, f, sort_keys=True, default=str, ensure_ascii=False, separators=(",", ":")
            )
            f.flush()
            os.fsync(f.fileno())
        if hashlib.sha256(proof.read_bytes()).hexdigest() != digest:
            raise ValueError("Could not persist payment evidence")
        published = publish_staged(
            config,
            revision_store(config),
            DATASET,
            updates,
            run_id=run_id,
            metadata={
                "reason": "payment_dates_only",
                "matched": updates.height,
                "input_revisions": rev,
                "proof": proof.relative_to(config.meta_root).as_posix(),
                "plan_sha256": digest,
            },
            partition_col="ex_date",
            symbols=frozenset(updates["symbol"]),
        )
        if not published:
            raise RuntimeError("Expected a new corporate actions revision")
        report.update(published, applied=True, run_id=run_id, plan_path=str(proof))
        return report
