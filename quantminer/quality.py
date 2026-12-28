"""Read-only daily research checks. The native audit remains authoritative."""

import argparse
import json
import math
from collections import Counter
from datetime import UTC, date, datetime
from pathlib import Path

import duckdb

from quantminer.runtime import LAKE

SQL = Path(__file__).with_name("daily_checks.sql").read_text(encoding="utf-8")
DB = LAKE / "duckdb" / "cnequity.duckdb"
from quantminer.runtime import AIR

REPORTS = AIR / "quality"


def rows(conn, sql, day):
    query = conn.execute(sql, {"day": day})
    names = [d[0] for d in query.description]
    return [dict(zip(names, row, strict=True)) for row in query.fetchall()]


def inspect(conn, day):
    calendar = rows(conn, "SELECT is_trading FROM trading_calendar WHERE trade_date=$day", day)
    if len(calendar) != 1 or calendar[0]["is_trading"] is None:
        return {"state": "blocked", "reason": "calendar_unknown"}
    if not calendar[0]["is_trading"]:
        return {"state": "closed", "reason": "non_trading_day"}
    totals = rows(
        conn,
        """
        SELECT count(*) AS bars, count(DISTINCT symbol) AS securities,
               countif(symbol IS NULL) AS null_keys, countif(volume>0) AS traded
        FROM daily_bars WHERE trade_date=$day
    """,
        day,
    )[0]
    if not totals["traded"]:
        return {"state": "blocked", "reason": "no_traded_bars", **totals}
    issues = rows(conn, SQL, day)
    finance = rows(
        conn,
        """
        SELECT count(*) AS items,
          countif(announce_date IS NULL OR announce_date<DATE '2001-01-01'
             OR announce_date<CASE WHEN regexp_full_match(report_period,'[0-9]{4}Q[1-4]')
                THEN last_day(make_date(left(report_period,4)::int,right(report_period,1)::int*3,1))
             END) AS invalid_announcement,
          coalesce(countif(announce_date>$day OR available_at::date>$day
             OR source_published_at::date>$day),0) AS not_yet_available,
          countif(observed_at IS NULL OR observed_at::date>$day
             OR vintage_kind IS DISTINCT FROM 'original') AS observation_review
        FROM financial_statement_items
    """,
        day,
    )[0]
    blocked = (
        totals["null_keys"]
        or totals["bars"] != totals["securities"]
        or not finance["items"]
        or finance["invalid_announcement"]
        or any(i["severity"] == "block" for i in issues)
    )
    return {
        "state": "blocked" if blocked else "passed",
        **totals,
        "finance": finance,
        "counts": dict(Counter(i["reason"] for i in issues)),
        "issues": issues,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("day", type=date.fromisoformat)
    parser.add_argument("--key", default="manual")
    args = parser.parse_args()
    if not args.key.isalnum():
        parser.error("Invalid report key")
    REPORTS.mkdir(mode=0o700, parents=True, exist_ok=True)
    from time import time_ns

    path = REPORTS / f"{args.day}-{args.key}-{time_ns()}.json"
    report = {
        "date": str(args.day),
        "run": args.key,
        "checked": datetime.now(UTC).isoformat(),
    }
    try:
        with duckdb.connect(str(DB), read_only=True) as conn:
            conn.execute("SET threads=3; SET TimeZone='Asia/Shanghai'")
            report.update(inspect(conn, args.day))
    except (duckdb.Error, OSError, ValueError) as exc:
        report.update(state="blocked", reason="read_error", detail=str(exc)[:500])
    for issue in report.get("issues", []):
        for k, v in issue.items():
            if isinstance(v, float) and not math.isfinite(v):
                issue[k] = str(v)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(report, default=str, allow_nan=False, ensure_ascii=False))
    tmp.replace(path)
    print(path, {k: v for k, v in report.items() if k != "issues"})
    if report["state"] == "closed":
        raise SystemExit(99)
    if report["state"] == "blocked":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
