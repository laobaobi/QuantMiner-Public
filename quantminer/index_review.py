"""Read-only, date-bound constituent checks. Never backfill membership or weights."""

from collections import defaultdict
from datetime import date
from hashlib import sha256

from cnequity.datasets.index_constituents.index_snapshots import INDEX_COUNTS

from quantminer.runtime import sql_rows
from quantminer.spec import INDICES


def _digest(members):
    return sha256("\n".join(sorted(members)).encode()).hexdigest()


def _reviews(version, cutoff):
    """No production review files are bundled. Leave assessments unverified."""
    return {}


def _compare(row, members, review):
    if not review or row["duplicates"] or _digest(members) != review["published"]:
        return []
    missing, extra = set(review["missing"]), set(review["extra"])
    checked = (members - extra) | missing
    if (
        missing & members
        or not extra <= members
        or len(checked) != review["count"]
        or _digest(checked) != review["reference"]
    ):
        return []
    row.update(
        anchor=review.get("anchor"),
        comparison=review["type"],
        reference_count=review["count"],
        missing=len(missing),
        extra=len(extra),
        matches=not (missing or extra),
        swaps=review.get("swaps"),
        effective=review.get("effective"),
        sources=review["sources"],
    )
    return [
        (sym, status)
        for group, status in [(missing, "missing"), (extra, "extra")]
        for sym in sorted(group)
    ]


def _source(rows):
    return ", ".join(sorted({r["source"] or "unknown" for r in rows}))


def reconcile(db, cutoff, version):
    day = date.fromisoformat(str(cutoff))
    evidence = _reviews(version, day)
    # Only pull two books per index. An old weighted book is a dated fact,
    # never an input to the current weight or membership column.
    history = sql_rows(
        db,
        """with books as (
            select index_symbol,as_of_date,
                   count(*) as n, count(weight) as weighted
            from index_constituents where as_of_date<=?
            group by 1,2)
          select index_symbol, count(*) as observations,
                 max(as_of_date) filter (where n=weighted) as last_weight
          from books group by 1""",
        [day],
    )
    raw = sql_rows(
        db,
        """select index_symbol,symbol,as_of_date,weight,source,
               timezone('Asia/Shanghai', fetched_at)::date as captured
           from index_constituents where as_of_date<=?
           qualify dense_rank() over(partition by index_symbol order by as_of_date desc)<=2""",
        [day],
    )
    meta = {r["index_symbol"]: r for r in history}
    groups = defaultdict(lambda: defaultdict(list))
    for r in raw:
        groups[r["index_symbol"]][r["as_of_date"]].append(r)
    results = []
    diffs = []
    for code in sorted(set(INDEX_COUNTS) | set(groups)):
        books = groups[code]
        dates = sorted(books, reverse=True)
        rec = {"code": code, "name": INDICES.get(code, code), "expected": INDEX_COUNTS.get(code)}
        rec.update(meta.get(code, {}))
        results.append(rec)
        if not dates:
            rec.update(comparison="absent")
            continue
        latest = dates[0]
        rows = books[latest]
        current = {r["symbol"] for r in rows if r["symbol"]}
        stamps = [r["captured"] for r in rows if r["captured"]]
        rec.update(
            latest=latest,
            count=len(current),
            duplicates=len(rows) - len(current),
            weighted=sum(r["weight"] is not None for r in rows),
            source=_source(rows),
            captured=max(stamps, default=None),
            comparison="unchecked" if latest == day else "stale",
        )
        if len(dates) > 1:
            prior = books[dates[1]]
            before = {r["symbol"] for r in prior if r["symbol"]}
            rec.update(
                previous=dates[1],
                prior_source=_source(prior),
                previous_count=len(before),
                plus=len(current - before),
                minus=len(before - current),
            )
        if latest == day:
            for symbol, status in _compare(rec, current, evidence.get(code)):
                diffs.append(
                    {
                        "index": code,
                        "symbol": symbol,
                        "side": status,
                        "type": "B"
                        if symbol.endswith(".SH") and symbol.startswith("900")
                        else "other",
                    }
                )
    if diffs:
        names = sql_rows(
            db,
            """select symbol,name,list_date,asset_type from instruments
            where symbol in (select unnest(?))""",
            [[d["symbol"] for d in diffs]],
        )
        by_symbol = {r["symbol"]: r for r in names}
        for diff in diffs:
            item = by_symbol.get(diff["symbol"])
            if item and (not item["list_date"] or item["list_date"] <= day):
                diff.update(name=item["name"], listed=item["list_date"])
                if diff["type"] == "other" and item["asset_type"] == "stock":
                    diff["type"] = "A"
    return {
        "cutoff": day,
        "version": version,
        "rows": results,
        "differences": diffs,
        "anchor": next((row["anchor"] for row in results if row.get("anchor")), None),
    }
