# QuantMiner public edition: modified from CNEquity 0.29.0. See DaTa/NOTICE.
"""Offline, date-only corroboration of a scoped cash ledger from exact source bytes."""

from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from cnequity.datasets.corporate_actions.baostock import _parse_repair_row, to_baostock_symbol
from cnequity.datasets.corporate_actions.baostock_dividend_replay import decode_wire
from cnequity.datasets.payment_dates.cninfo_funds import FULL_SEARCH_SCOPE
from cnequity.datasets.payment_dates.fundf10 import distributions, fund_url
from cnequity.datasets.payment_dates.notice_receipts import notice_facts
from cnequity.storage.raw_archive import RawPayloadArchive

DATASET = "corporate_actions"


@dataclass
class Receipts:
    """Proof locations are relative to the declared roots, never taken from a vendor URL."""

    facts: dict = field(default_factory=lambda: defaultdict(list))
    venues: dict = field(default_factory=lambda: defaultdict(set))
    blocked: dict = field(default_factory=dict)
    digests: list = field(default_factory=list)
    ignored: int = 0
    empty_pages: int = 0

    def read(self, store, path, meta, root):
        header = meta.get("http_metadata") or {}
        if (
            meta.get("metadata_path") != path
            or meta.get("dataset") != DATASET
            or header.get("wire_exact") is not True
            or header.get("replayed_from")
            or not meta.get("run_id")
            or not meta.get("payload_sha256")
        ):
            raise ValueError(f"Not a live exact observation: {path}")
        blob = store.read(meta)
        if hashlib.sha256(blob).hexdigest() != meta["payload_sha256"]:
            raise ValueError(f"Bad receipt hash: {path}")
        stable = json.dumps(meta, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        self.digests.append((root, path, hashlib.sha256(stable.encode()).hexdigest()))
        return blob

    def add(self, symbol, fact, meta, root):
        key = symbol, fact["ex_date"]
        if fact["payment_source"].startswith(
            ("fund_notice:sse:", "eastmoney:fundf10:")
        ) and fact.get("record_date"):
            self.venues[key].add(
                (meta["payload_sha256"], fact["record_date"], fact.get("off_exchange_payment_date"))
            )
        self.facts[key].append(
            {
                "symbol": symbol,
                "ex_date": fact["ex_date"],
                "action_type": "cash_dividend",
                "payment_date": fact["payment_date"],
                "payment_source": fact["payment_source"],
                "cash_dividend": fact["cash_dividend"],
                "bonus_ratio": 0.0,
                "transfer_ratio": 0.0,
                "evidence_root": root,
                "path": meta["metadata_path"],
                "url": meta.get("url"),
                "observed_at": meta["captured_at"],
                "sha256": meta["payload_sha256"],
            }
        )


def _stock(book, store, path, meta, root, symbol, targets):
    p = meta["request_params"]
    year = p["year"]
    if type(year) is not int or not any(d.year == year for d in targets):
        return
    if (
        p.get("year_type") != "operate"
        or meta["http_metadata"].get("protocol") != "baostock"
        or meta["payload_format"] != "bytes"
        or not meta["request_scope"].startswith("payment-dates:")
        or p["symbol"] != to_baostock_symbol(symbol)
    ):
        raise ValueError("Invalid Baostock dividend request identity")
    # Legacy dividend replay remains restricted to earlier years. Recent years
    # require a new live capture, never an old or replayed vendor cache.
    observed = datetime.fromisoformat(meta["captured_at"])
    if year >= 2025 and (
        not meta["request_scope"].startswith("payment-dates:live:")
        or not timedelta(0) <= datetime.now(UTC) - observed <= timedelta(hours=48)
    ):
        book.ignored += 1
        return
    raw = book.read(store, path, meta, root)
    fields, rows = decode_wire(raw, p["symbol"], year, allow_empty_page=True)
    if not rows:
        book.empty_pages += 1
    pos = {k: i for i, k in enumerate(fields)}
    issues = []
    for row in rows:
        for r in _parse_repair_row(symbol, row, pos, date(year, 1, 1), date(year, 12, 31), issues):
            if r["action_type"] != "cash_dividend" or r["ex_date"] not in targets:
                continue
            if (
                r["payment_date"]
                and row[pos["dividPayDate"]].strip() == r["payment_date"].isoformat()
            ):
                book.add(symbol, r, meta, root)
    for issue in issues:
        if issue.get("ex_date"):
            book.blocked[symbol, date.fromisoformat(str(issue["ex_date"]))] = (
                "vendor_amount_conflict"
            )


def read_receipts(roots: list[Path], targets: dict, funds: set[str]) -> Receipts:
    """Use native archives for the requested keys. Source failures cannot manufacture a row."""
    book = Receipts()
    stocks = {to_baostock_symbol(s): s for s in set(targets) - funds}
    for root, directory in enumerate(roots):
        if not (directory / "meta/raw" / DATASET).is_dir():
            raise ValueError(f"No corporate action receipts under {directory}")
        store = RawPayloadArchive(directory / "meta", enabled=True, datasets=[DATASET])
        notices = defaultdict(list)
        for src in ("baostock", "eastmoney", "exchange", "cninfo"):
            for path, meta in store.sidecars(DATASET, src):
                p = meta.get("request_params") or {}
                if meta.get("source") != src:
                    raise ValueError("Receipt source mismatch")
                if src == "baostock":
                    if symbol := stocks.get(p.get("symbol")):
                        _stock(book, store, path, meta, root, symbol, targets[symbol])
                elif src == "eastmoney":
                    symbol = p.get("symbol")
                    if not (
                        symbol in funds and symbol in targets and p.get("table") == "fundf10.fhsp"
                    ):
                        continue
                    if (
                        meta["response_status"] != 200
                        or meta["url"] != fund_url(symbol)
                        or meta["request_scope"] != f"cash:fundf10:{symbol}"
                        or meta["http_metadata"].get("response_envelope") != "html"
                    ):
                        raise ValueError("Unexpected fund receipt")
                    for fact in distributions(book.read(store, path, meta, root), symbol):
                        if fact["ex_date"] in targets[symbol]:
                            label = "eastmoney:fundf10:distribution"
                            book.add(symbol, dict(fact, payment_source=label), meta, root)
                else:
                    scope = str(meta.get("request_scope") or "")
                    kind, _, suffix = scope.partition(":")
                    symbol, _, window = suffix.partition(":")
                    if symbol not in targets or not window:
                        continue
                    if kind not in {
                        "sse-fund-payment",
                        "cninfo-fund-payment",
                        FULL_SEARCH_SCOPE,
                        "cninfo-payment-notices",
                    }:
                        continue
                    if (
                        (kind == "sse-fund-payment") != (src == "exchange")
                        or (kind != "cninfo-payment-notices") != (symbol in funds)
                        or (src == "exchange" and not symbol.endswith(".SH"))
                    ):
                        raise ValueError("Notice does not match its source or instrument class")
                    if symbol in funds and window not in {str(day.year) for day in targets[symbol]}:
                        continue
                    notices[symbol, src, meta["run_id"], scope].append((path, meta))
        for (symbol, src, _, scope), items in sorted(notices.items()):
            wanted = targets[symbol]
            if symbol in funds:
                wanted = {d for d in wanted if d.year == int(scope.split(":")[-1])}
            records = [(m, book.read(store, p, m, root)) for p, m in items]
            facts, blocked = notice_facts(
                records,
                symbol,
                wanted,
                sh=src == "exchange",
                is_fund=symbol in funds,
                full_search=scope.startswith(FULL_SEARCH_SCOPE + ":"),
            )
            for f, m in facts:
                book.add(symbol, f, m, root)
            for dt, reason in blocked.items():
                book.blocked[symbol, dt] = reason
    return book


def _listed_schedule(book, key, rows, calendar):
    """Resolve one mixed F10 row only when a single original notice explains both dates."""
    if len(rows) != 2 or not key[0].endswith(".SH"):
        return None
    notice, vendor = rows
    if not notice["payment_source"].startswith("fund_notice:sse:"):
        notice, vendor = vendor, notice
    if not (
        notice["payment_source"].startswith("fund_notice:sse:")
        and vendor["payment_source"] == "eastmoney:fundf10:distribution"
        and notice["cash_dividend"] == vendor["cash_dividend"]
    ):
        return None
    venue = book.venues.get(key, set())
    registered = {
        reg for sha, reg, otc in venue if sha == notice["sha256"] and otc == vendor["payment_date"]
    }
    if len(venue) != 2 or len(registered) != 1:
        return None
    reg = next(iter(registered))
    if (vendor["sha256"], reg, None) not in venue or not (
        reg in calendar
        and vendor["payment_date"] in calendar
        and reg < key[1] < vendor["payment_date"] < notice["payment_date"]
    ):
        return None
    return dict(
        notice,
        venue_check={
            "record_date": reg,
            "off_exchange_payment_date": vendor["payment_date"],
            "secondary_sha256": vendor["sha256"],
        },
    )


def choose(book, old, calendar):
    """A vendor disagreement is a review item. Never select whichever was observed last."""
    key = old["symbol"], old["ex_date"]
    if reason := book.blocked.get(key):
        return None, reason
    rows = book.facts.get(key, [])
    if not rows:
        return None, "no_verified_source"
    if len({r["payment_date"] for r in rows}) != 1:
        listed = _listed_schedule(book, key, rows, calendar)
        if listed is None:
            return None, "conflicting_payment_dates"
        rows = [listed]
    if any(not math.isfinite(r["cash_dividend"]) or r["cash_dividend"] <= 0 for r in rows):
        return None, "invalid_cash"
    amount = old["cash_dividend"]
    if not math.isfinite(amount) or any(
        abs(r["cash_dividend"] - amount) > max(1e-8, abs(amount) * 1e-7) for r in rows
    ):
        return None, "economic_amount_conflict"
    due = rows[0]["payment_date"]
    if not key[1] <= due <= key[1] + timedelta(days=90):
        return None, "payment_outside_window"
    if due not in calendar or key[1] not in calendar:
        return None, "outside_verified_sessions"
    official = [
        r for r in rows if r["payment_source"].startswith(("fund_notice:", "issuer_notice:"))
    ]
    if len({r["sha256"] for r in official}) > 1:
        return None, "ambiguous_issuer_notices"
    return min(official or rows, key=lambda r: (r["sha256"], r["path"])), None
