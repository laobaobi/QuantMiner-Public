"""Read-only data contracts and observed inventory for the research dashboard."""

import json
import os
from datetime import UTC, date, datetime

import duckdb
from cnequity.domain.canonical import PRIMARY_KEYS
from cnequity.domain.datasets import DATASETS

from quantminer.classification import DB

DATES = {
    "fund_metrics": "as_of_date",
    "fund_nav": "nav_date",
    "financial_statement_items": "announce_date",
    "share_structure": "change_date",
    "corporate_actions": "ex_date",
    "valuation_metrics": "trade_date",
    "trading_status": "trade_date",
    "index_bars": "trade_date",
    "index_constituents": "as_of_date",
    "macro_indicators": "obs_date",
    "fund_flow": "trade_date",
    "announcement_index": "announce_date",
    "flash_news_wire": "publish_date",
    "etf_profiles": "as_of_date",
    "industry_members": "as_of_date",
}
from quantminer.runtime import STATE

ROOT = STATE / "inventory"


# Source restrictions are part of each inventory export, not a redistribution grant.
LIMITS = {
    "fund_metrics": "Exchange snapshots only. Shares in units. SZSE NAV date unknown. SSE shares from previous session.",
    "fund_nav": "CNY per unit. Latest ETF directory excluding cash funds. NAV date is not publication time. No survivorship-free claim.",
    "financial_statement_items": "Reported units. Use native strict PIT with observations. Reconstructed and unclassified versions require review.",
    "share_structure": "Require both announcement and effective dates. Future changes cannot be applied early.",
    "corporate_actions": "Ex-date is not announcement or payment date.",
    "valuation_metrics": "EastMoney snapshots and Baostock history. Check total_mv_basis and shares_as_of.",
    "trading_status": "Sparse statuses include inferred states. Absence does not mean tradable.",
    "index_bars": "Index points. Series start dates differ.",
    "index_constituents": "Historical CNI coverage is limited. Never project current membership backwards.",
    "macro_indicators": "Observation dates may precede release. Units vary by indicator.",
    "fund_flow": "No historical coverage inferred from current observations.",
    "announcement_index": "CNINFO metadata, not the full disclosure text.",
    "flash_news_wire": "Optional feed. No news history inferred.",
    "etf_profiles": "Observed directory, not an inception history.",
    "industry_members": "Classification system and effective date must match.",
}
CADENCE = {
    "fund_nav": "daily_and_backfill",
    "fund_flow": "optional",
    "flash_news_wire": "optional",
    "industry_members": "daily_and_monthly",
}


def evidence(db, day):
    # Public edition has no pre-approved issuer dossier.
    versions = db.execute("""select coalesce(vintage_kind,'unclassified'), count(*),count(revision_id),
                count(observed_at),count(available_at) from financial_statement_items group by 1 order by 1""").fetchall()
    return {
        "source": None,
        "expected": {},
        "actual": [],
        "sample": None,
        "values_match": False,
        "all_original": False,
        "versions": [
            dict(zip(("kind", "rows", "revision_ids", "observed", "available"), r, strict=True))
            for r in versions
        ],
    }


def inventory(conn, day, *, audit=False):
    result = {}
    tables = {row[0] for row in conn.execute("show tables").fetchall()}
    for name, clock in DATES.items():
        spec = DATASETS[name]
        keys = PRIMARY_KEYS[name]
        entity = {
            "macro_indicators": "indicator_id",
            "flash_news_wire": "wire_source",
            "index_constituents": "index_symbol",
        }.get(name, "symbol")
        extra = ""
        if audit:
            extra = ", count(*)-count(distinct (" + ",".join(keys) + ")) AS duplicate_keys"
        if name not in tables:
            if name != "fund_nav":
                raise ValueError(f"Missing required view: {name}")
            result[name] = {
                "rows_total": 0,
                "first_date": None,
                "last_effective_date": None,
                "future_rows": 0,
                "state": "not_published",
                "key": keys,
                "primary": spec.sources.primary_source,
                "limitations": LIMITS[name],
                "cadence": CADENCE[name],
                "access": "unverified_no_redistribution",
            }
            continue
        row = conn.execute(
            f"""select count(*) as rows_total, min({clock}) as first_date,
          max({clock}) filter(where {clock}<=?) as last_effective_date,
          count(*) filter(where {clock}>?) as future_rows,
          count(distinct {entity}) as entities, count(distinct {clock}) as dates,
          string_agg(distinct source,',' order by source) as sources,
          max(fetched_at) as last_fetch {extra} from {name}""",
            [day, day],
        )
        data = dict(zip([x[0] for x in row.description], row.fetchone(), strict=True))
        result[name] = dict(
            **data,
            date_field=clock,
            entity_field=entity,
            key=keys,
            units=spec.unit_contract,
            primary=spec.sources.primary_source,
            backfill=spec.sources.backfill_source,
            semantics=spec.fetch_semantics,
            access="unverified_no_redistribution",
            state="observed" if data["rows_total"] else "empty",
            limitations=LIMITS[name],
            cadence=CADENCE.get(name, "daily"),
        )
    return result


def publish(day, *, audit=False):
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    with duckdb.connect(str(DB), read_only=True) as db:
        db.execute("SET threads=2;SET memory_limit='4GB'")
        result = inventory(db, day, audit=audit)
        checks = evidence(db, day) if audit else None
    path = ROOT / ("audit.json" if audit else "inventory.json")
    temp = path.with_suffix(f".{os.getpid()}.tmp")
    temp.write_text(
        json.dumps(
            {
                "as_of": day,
                "generated": datetime.now(UTC),
                "datasets": result,
                "disclosure_check": checks,
            },
            default=str,
            ensure_ascii=False,
            indent=2,
        )
    )
    temp.replace(path)
    for key, r in result.items():
        print(
            key,
            r["rows_total"],
            r["first_date"],
            r["last_effective_date"],
            r["future_rows"],
            r.get("duplicate_keys", "-"),
        )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--daily", type=date.fromisoformat)
    args = parser.parse_args()
    publish(args.daily or date.today(), audit=args.daily is None)
