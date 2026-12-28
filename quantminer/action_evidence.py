"""Read-only explanations for missing same-code actions.

Match *prices*, never create securities or book cash from a factor jump.
This module is deliberately not imported by signal generation or settlement.
"""

import math
import re
from collections import Counter, defaultdict
from datetime import date

from quantminer.stock_identity import changes

TOLERANCE = 0.005  # half a fen per share; tighter than the source's candidate screen
_NOTICE = re.compile(
    r"https://static\.cninfo\.com\.cn/finalpage/(\d{4}-\d{2}-\d{2})/(\d+)\.PDF", re.IGNORECASE
)


def _notices():
    """Unverified notices cannot change the result of an evidence check."""
    return {}


def _reorganization(row, record):
    if not record:
        return
    day = str(row["trade_date"])
    first = str(row["previous"])
    if (
        (row["symbol"], first, day) != (record["symbol"], record["previous"], record["day"])
        or not first < record["date"] <= day
        or row["prior_close"] != record["close"]
        or not math.isclose(record["step"], row["delta"], abs_tol=1e-12, rel_tol=0)
    ):
        return
    docs = record["announcements"]
    for doc in docs:
        src = _NOTICE.fullmatch(doc["url"])
        if (
            not src
            or src.groups() != (doc["published"], doc["id"])
            or not doc["code_found"]
            or doc["published"] > day
            or not re.fullmatch(r"[0-9a-f]{64}", doc["sha256"])
        ):
            return
    if not all(any(d[k] for d in docs) for k in ("price", "date", "ratio")):
        return
    status = {d["allocation"] for d in docs if d["allocation"]}
    if not status or not status <= {"zero_increment", "no_distribution"}:
        return
    allocation = "no_distribution" if "no_distribution" in status else "zero_increment"
    return {
        "kind": "reorganization",
        "allocation": allocation,
        "ex_date": record["date"],
        "price": record["reference"],
        "sources": [{"url": d["url"], "sha256": d["sha256"]} for d in docs],
    }


def _cash_and_bonus(row, item, events):
    if not item or row["trade_date"] >= item.effective_date:
        return
    when = {
        d: t for d, t in events[item.successor].items() if row["previous"] < d <= row["trade_date"]
    }
    if len(when) != 1:
        return
    [(day, actions)] = when.items()
    types = sorted(a[0] for a in actions)
    if types not in (["cash_dividend"], ["bonus", "cash_dividend"]):
        return
    cash = shares = 0.0
    for kind, amount, bonus, transfer in actions:
        if any(
            x is not None and (not math.isfinite(x) or x < 0) for x in (amount, bonus, transfer)
        ):
            return
        if kind == "cash_dividend":
            if not amount or bonus or transfer:
                return
            cash = amount
        else:
            if amount or not (bonus or transfer):
                return
            shares = (bonus or 0) + (transfer or 0)
    return {
        "kind": "renamed",
        "ex_date": str(day),
        "successor": item.successor,
        "price": (row["prior_close"] - cash) / (1 + shares),
        "cash": cash,
        "bonus": shares,
        "sources": [{"url": item.announcement_url, "sha256": item.document_sha256}],
    }


def explain(db, pack):
    """Annotate the visible slice while preserving the original rows, ordering and denominator."""
    cutoff = date.fromisoformat(str(pack["cutoff"]))
    try:
        pairs = {e.predecessor: e for e in changes() if e.effective_date <= cutoff}
    except ValueError:
        pairs = {}
    needed = sorted({pairs[r["symbol"]].successor for r in pack["rows"] if r["symbol"] in pairs})
    actions = defaultdict(lambda: defaultdict(list))
    if needed:
        for symbol, day, *event in db.execute(
            """
           select symbol,ex_date,action_type,cash_dividend,bonus_ratio,transfer_ratio
           from corporate_actions where symbol in (select unnest(?::varchar[])) and ex_date<=?
        """,
            [needed, cutoff],
        ).fetchall():
            actions[symbol][day].append(event)
    index = _notices()
    totals = Counter(renamed=0, reorganization=0, pending=0)
    rows = []
    for row in pack["rows"]:
        review = None
        close = row["prior_close"]
        step = row["delta"]
        if (
            close
            and math.isfinite(close)
            and close > 0
            and step is not None
            and math.isfinite(step)
            and step > -1
            and row["previous"] < row["trade_date"] <= cutoff
        ):
            k = (row["symbol"], str(row["trade_date"]))
            proposed = (
                _cash_and_bonus(row, pairs.get(row["symbol"]), actions),
                _reorganization(row, index.get(k)),
            )
            matches = [
                e
                for e in proposed
                if e and e["price"] > 0 and abs(e["price"] - close / (1 + step)) <= TOLERANCE
            ]
            if len(matches) == 1:
                [match] = matches
                review = {
                    **match,
                    "inferred": close / (1 + step),
                    "error": match["price"] - close / (1 + step),
                }
        totals[review["kind"] if review else "pending"] += 1
        rows.append({**row, "review": review})
    return {**pack, "rows": rows, "reviewed": dict(totals), "dossier": bool(index)}
