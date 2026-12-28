# QuantMiner public edition: modified from CNEquity 0.29.0. See DaTa/NOTICE.
"""Exchange ETF metrics via the native snapshot writer."""

from datetime import date

import duckdb

from cnequity.config import Config
from cnequity.datasets.etf_profiles.metrics import fetch_metrics
from cnequity.domain.market_time import shanghai_today
from cnequity.orchestrator.outcomes import SourceUnavailableError
from cnequity.orchestrator.registry import register_step
from cnequity.run_scope import backfill_of
from cnequity.steps.common import SnapshotBackfillError
from cnequity.steps.etf_profiles import publish_exchange_snapshot


@register_step("fund_metrics", group="research", requires_workers=False)
def step_fund_metrics(config: Config, trade_date: date, run_id: str, context: dict) -> dict:
    observed = shanghai_today()
    if backfill_of(config).active or trade_date != observed:
        raise SnapshotBackfillError("Cannot backdate current ETF observations")
    if not config.sources.get("exchange", True) or not config.should_archive_raw("fund_metrics"):
        raise SourceUnavailableError("Exchange access and raw archive required")
    path = config.duckdb_path or config.data_root / "duckdb/cnequity.duckdb"
    with duckdb.connect(str(path), read_only=True) as db:
        previous = db.execute(
            "select max(trade_date) from trading_calendar where is_trading and trade_date < ?",
            [observed],
        ).fetchone()[0]
    if not previous or not 1 <= (observed - previous).days <= 15:
        raise ValueError("Missing trading calendar")
    frame, wire = fetch_metrics(config, observed, previous)
    return publish_exchange_snapshot(
        config, run_id, "fund_metrics", observed, frame, wire, f"exchange-fund-metrics:{observed}"
    )
