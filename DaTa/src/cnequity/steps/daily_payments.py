# QuantMiner public edition: modified from CNEquity 0.29.0. See DaTa/NOTICE.
"""Fill recent, verified payment dates inside the normal dated sync, before its audit.

The live source runs in a bounded capture-only child. The parent validates the
original bytes and only the native two-field publisher can change the lake.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import uuid4

import polars as pl

from cnequity.domain.symbols import is_all_a_symbol, is_cdr_symbol, is_etf_symbol
from cnequity.query.reader import load
from cnequity.steps.payment_receipts import repair_from_receipts
from cnequity.storage.read_context import ReadContext

# No more than eight small raw captures per class and one publication per day.
_CHUNK = {"stock": 32, "fund": 4}
_MAX_CALLS = 8
_SECONDS = 60
_LOOKBACK = 35


def _scope(cfg, start, end):
    rev = dict(ReadContext.capture(cfg, ["corporate_actions"], {}).revisions)
    frame = load("corporate_actions", config=cfg, start=start, end=end, revision_map=rev)
    groups = {"stock": set(), "fund": set()}
    if frame.is_empty():
        return rev, groups
    missing = frame.filter(
        (pl.col("action_type") == "cash_dividend")
        & pl.col("cash_dividend").is_finite()
        & (pl.col("cash_dividend") > 0)
        & pl.col("ex_date").is_between(start, end)
        & pl.col("payment_date").is_null()
        & pl.col("payment_source").is_null()
    )
    for symbol in missing["symbol"].unique().drop_nulls():
        code, _, exchange = symbol.partition(".")
        if exchange not in ("SH", "SZ") or not code.isascii():
            continue
        if is_etf_symbol(code, exchange):
            groups["fund"].add(symbol)
        elif is_all_a_symbol(code, exchange) and not is_cdr_symbol(code, exchange):
            groups["stock"].add(symbol)
    return rev, groups


def _rotate(codes, chunk, session):
    ordered = sorted(codes)
    if len(ordered) <= 1:
        return ordered
    # Let other codes go first on the next day if a vendor exhausted its budget.
    offset = (session.toordinal() * min(chunk, len(ordered) - 1)) % len(ordered)
    return ordered[offset:] + ordered[:offset]


def _collect(cfg, start, end, kind, symbols, target, timeout):
    args = [
        sys.executable,
        "-m",
        "cnequity",
        "repair",
        "payment-dates",
        "--config",
        str(cfg.config_path),
        "--symbols",
        ",".join(symbols),
        "--start",
        start.isoformat(),
        "--end",
        end.isoformat(),
        "--capture-to",
        str(target),
        "--apply",
    ]
    if kind == "fund":
        args.append("--issuer-notices-only")
    env = dict(os.environ, CNE_RATE_LIMIT_ROOT=str(cfg.rate_limit_root), CNE_LANG="en")
    env.pop("CNE_DAILY_PAYMENTS_FROM", None)
    try:
        result = subprocess.run(
            args,
            capture_output=True,
            check=True,
            timeout=timeout,
            env=env,
        )
    except subprocess.TimeoutExpired:
        return "timeout"
    except subprocess.CalledProcessError:
        return "capture_failed"
    try:
        proof = json.loads(result.stdout)
    except (ValueError, TypeError):
        return "invalid_response"
    if not isinstance(proof, dict):
        return "invalid_response"
    if (
        proof.get("published") is not False
        or proof.get("captured") is not True
        or proof.get("issuer_only") is not (kind == "fund")
        or not isinstance(proof.get("capture"), str)
        or Path(proof.get("capture", "")).resolve() != target.resolve()
        or target.is_symlink()
        or not (target / "meta/raw/corporate_actions").is_dir()
    ):
        return "missing_receipts"
    return "captured"


def _gather(cfg, start, session, kind, codes, work, roots, symbols):
    """A slow or unavailable source leaves its rows eligible on a later day."""
    deadline = monotonic() + _SECONDS
    size = _CHUNK[kind]
    todo = _rotate(codes, size, session)
    if 1 < len(todo) <= size:
        # With a small list a single broken response must not strand every peer.
        size = (len(todo) + 1) // 2
    failures = {}
    done = 0
    for i in range(_MAX_CALLS):
        remaining = deadline - monotonic()
        if not todo or remaining <= 1:
            break
        batch, todo = todo[:size], todo[size:]
        target = work / f"{kind}-{i}"
        state = _collect(cfg, start, session, kind, batch, target, min(30, remaining))
        if state != "captured":
            failures[state] = failures.get(state, 0) + len(batch)
            # A bad code cannot consume the other class's time or retry in a loop.
            size = max(1, size // 2)
            continue
        dest = cfg.meta_root / "payment_date_repairs" / "daily" / str(session) / uuid4().hex
        if not dest.resolve().is_relative_to(cfg.meta_root.resolve()) or target.is_symlink():
            raise ValueError("Invalid evidence destination")
        dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        target.rename(dest)
        roots.append(dest)
        symbols.extend(batch)
        done += len(batch)
    return {
        "status": "captured" if done == len(codes) else "pending",
        "symbols": len(codes),
        "attempted": len(codes) - len(todo),
        "captured": done,
        "failures": failures,
        "deferred": len(todo),
    }


def _validate(preview, rev, opts, funds):
    plan = preview["plan"]
    if (
        preview["applied"] is not False
        or not preview["plan_sha256"]
        or plan["input_revisions"]["corporate_actions"] != rev["corporate_actions"]
        or plan["symbols"] != opts["symbols"]
        or plan["start"] != str(opts["start"])
        or plan["end"] != str(opts["end"])
        or preview["requested_events"] != preview["matched_events"] + preview["unresolved_events"]
        or preview["requested_events"] < len(opts["symbols"])
        or len(plan["approved"]) != preview["matched_events"]
        or len(plan["unresolved"]) != preview["unresolved_events"]
    ):
        raise ValueError("Incremental payment scope or revision changed")
    for row in plan["approved"]:
        prefix = "fund_notice:" if row["symbol"] in funds else "baostock:"
        if (
            row["symbol"] not in opts["symbols"]
            or not row["payment_source"].startswith(prefix)
            or not opts["start"] <= row["ex_date"] <= opts["end"]
            or row["action_type"] != "cash_dividend"
        ):
            raise ValueError("Unexpected incremental payment source or event")


def refresh_recent(cfg, first: date, session: date) -> dict:
    """Do not reopen a historical repair. Missing papers stay receivable."""
    start = max(first, session - timedelta(days=_LOOKBACK - 1))
    if start > session or not cfg.config_path:
        raise ValueError("Invalid incremental payment date scope")
    rev, groups = _scope(cfg, start, session)
    report = {
        "start": str(start),
        "end": str(session),
        "sources": {},
        "missing_symbols": sum(map(len, groups.values())),
        "attempted_symbols": 0,
        "captured_symbols": 0,
        "requested_events": 0,
        "matched_events": 0,
        "unresolved_events": 0,
        "applied": False,
        "status": "current",
    }
    if not report["missing_symbols"]:
        return report
    roots = []
    symbols = []
    report["status"] = "pending"
    # The child only collects evidence. Never put a timeout on publication.
    with TemporaryDirectory(prefix=".cne-payment-", dir=cfg.data_root.parent) as work:
        for kind, codes in groups.items():
            if codes:
                state = _gather(cfg, start, session, kind, codes, Path(work), roots, symbols)
                report["sources"][kind] = state
                report["attempted_symbols"] += state["attempted"]
    report["captured_symbols"] = len(symbols)
    if not roots:
        return report
    opts = dict(symbols=sorted(symbols), start=start, end=session, roots=roots)
    preview = repair_from_receipts(cfg, **opts, details=True)
    _validate(preview, rev, opts, groups["fund"])
    proof = preview
    if preview["matched_events"]:
        proof = repair_from_receipts(cfg, **opts, expected=preview["plan_sha256"], apply=True)
        if proof["applied"] is not True or proof["plan_sha256"] != preview["plan_sha256"]:
            raise RuntimeError("Incremental payment publication failed")
    report.update(
        {
            k: proof[k]
            for k in (
                "applied",
                "requested_events",
                "matched_events",
                "unresolved_events",
                "reasons",
                "by_source",
                "plan_sha256",
                "receipts",
                "revision",
                "run_id",
            )
            if k in proof
        }
    )
    if len(symbols) == report["missing_symbols"] and not proof["unresolved_events"]:
        report["status"] = "complete"
    return report
