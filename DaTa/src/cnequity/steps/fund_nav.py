# QuantMiner public edition: modified from CNEquity 0.29.0. See DaTa/NOTICE.
"""Dated ETF unit values. Never execute provider JavaScript or infer publication time."""

import json
import math
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import duckdb
import httpx

from cnequity.config import Config
from cnequity.domain.schemas import frame_from_rows
from cnequity.domain.symbols import require_listed_fund_symbols
from cnequity.orchestrator.outcomes import SourceUnavailableError
from cnequity.orchestrator.registry import register_step
from cnequity.run_scope import backfill_of
from cnequity.sources.eastmoney_client import EastMoneyClient
from cnequity.steps.http_common import write_fetched
from cnequity.storage import StagingWriter

ZONE = ZoneInfo("Asia/Shanghai")


def parse_nav(raw, symbol, start, end):
    text = raw.decode("utf-8")
    if not re.fullmatch(r"[0-9]{6}\.(SH|SZ)", symbol) or not re.search(
        r'\bvar\s+fS_code\s*=\s*"' + symbol[:6] + '";', text
    ):
        raise ValueError("Fund identity mismatch")
    marker = re.search(r"\bvar\s+Data_netWorthTrend\s*=\s*", text)
    if not marker or re.search(r"\bishb\s*=\s*true", text):
        raise ValueError("No unit NAV series")
    series, _ = json.JSONDecoder().raw_decode(text, marker.end())
    if not isinstance(series, list):
        raise ValueError("Invalid series")
    values = {}
    for point in series:
        stamp = datetime.fromtimestamp(point["x"] / 1000, ZONE)
        day = stamp.date()
        if not start <= day <= end:
            continue
        value = float(point["y"])
        if not math.isfinite(value) or value <= 0 or day in values:
            raise ValueError("Invalid or duplicate NAV")
        values[day] = value
    if not values:
        raise ValueError("No observations in window")
    return frame_from_rows(
        [{"symbol": symbol, "nav_date": day, "nav": v} for day, v in values.items()], "fund_nav"
    )


def recent_nav(raw, symbol, start, end):
    """The trailing eleven calendar days fit one page. Never accept a truncated one."""
    report = json.loads(raw)
    data = report.get("Data") or {}
    rows = data.get("LSJZList") or []
    if report.get("ErrCode") != 0 or not rows or len(rows) != report.get("TotalCount"):
        raise ValueError("Empty or truncated net value page")
    values = {}
    for row in rows:
        day = date.fromisoformat(row["FSRQ"])
        value = float(row["DWJZ"])
        if day in values or not start <= day <= end or not math.isfinite(value) or value <= 0:
            raise ValueError("Invalid daily unit value")
        values[day] = value
    return frame_from_rows(
        [{"symbol": symbol, "nav_date": day, "nav": v} for day, v in values.items()], "fund_nav"
    )


def _unit_nav_symbols(conn, as_of: date) -> list[str]:
    """Money-market ETFs do not publish the unit series requested here."""
    return [
        row[0]
        for row in conn.execute(
            """
            SELECT DISTINCT symbol FROM etf_profiles
            WHERE as_of_date = ?
              AND classification_basis <> 'sse_official_subclass:05'
              AND coalesce(investment_category, '') <> '货币市场基金'
            ORDER BY symbol
            """,
            [as_of],
        ).fetchall()
    ]


def _directory(config, trade_date, run_id, context, window) -> tuple[list[str], str, date | None]:
    """Use this run's sealed directory before compact, never another run's staging."""
    if window.symbols is not None:
        symbols = sorted(set(window.symbols))
        require_listed_fund_symbols(symbols)
        return symbols, "explicit", None

    receipt = context.get("fund_nav_directory") if not window.active else None
    if receipt is not None:
        if receipt.get("run_id") != run_id or receipt.get("date") != trade_date.isoformat():
            raise ValueError("Wrong run or date on ETF directory receipt")
        writer = StagingWriter(config.staging_root)
        files = writer.list_run_files("etf_profiles", run_id)
        if (
            len(files) != 1
            or files[0].name != "part-batch-0.parquet"
            or files[0].resolve().parent
            != config.staging_root.resolve() / "etf_profiles" / f"run_id={run_id}"
            or files[0].is_symlink()
            or not writer.is_sealed(files[0], "etf_profiles", run_id)
        ):
            raise ValueError("Expected one sealed ETF directory for this run")
        with duckdb.connect() as conn:
            conn.read_parquet(str(files[0]), hive_partitioning=False).create_view("etf_profiles")
            rows, unique, today = conn.execute(
                "SELECT count(*), count(DISTINCT symbol), countif(as_of_date = ?) FROM etf_profiles",
                [trade_date],
            ).fetchone()
            if not rows or not rows == unique == today == receipt.get("rows"):
                raise ValueError("Incomplete or mixed-date ETF directory")
            return _unit_nav_symbols(conn, trade_date), "same_run", trade_date

    # Standalone runs and unavailable directories can use the last committed
    # snapshot. Historical backfills keep their original full-directory scope.
    path = config.duckdb_path or config.data_root / "duckdb/cnequity.duckdb"
    with duckdb.connect(str(path), read_only=True) as conn:
        as_of = conn.execute(
            "SELECT max(as_of_date) FROM etf_profiles WHERE as_of_date <= ?",
            [date.max if window.active else trade_date],
        ).fetchone()[0]
        if as_of is None:
            raise SourceUnavailableError("No committed ETF directory for NAV")
        return _unit_nav_symbols(conn, as_of), "committed", as_of


@register_step("fund_nav", group="research", requires_workers=False, depends_on=["etf_profiles"])
def step_fund_nav(config: Config, trade_date: date, run_id: str, context: dict) -> dict:
    if not config.sources.get("eastmoney", True) or not config.should_archive_raw("fund_nav"):
        raise SourceUnavailableError("EastMoney and original payload archive required")
    window = backfill_of(config)
    end = window.end or trade_date
    start = window.start or end - timedelta(days=10)
    symbols, directory, as_of = _directory(config, trade_date, run_id, context, window)
    failed = {}
    count = 0
    with EastMoneyClient(config=config) as client:
        for symbol in symbols:
            if not re.fullmatch(r"[0-9]{6}\.(SH|SZ)", symbol):
                raise ValueError("Invalid fund symbol")
            url = f"https://fund.eastmoney.com/pingzhongdata/{symbol[:6]}.js"
            params = {"symbol": symbol}
            try:
                if window.active:
                    response = client.get(url)
                else:
                    url = "https://api.fund.eastmoney.com/f10/lsjz"
                    params = {
                        "fundCode": symbol[:6],
                        "pageIndex": "1",
                        "pageSize": "20",
                        "startDate": str(start),
                        "endDate": str(end),
                    }
                    response = client.get(
                        url, params=params, headers={"Referer": "https://fundf10.eastmoney.com/"}
                    )
                response.raise_for_status()
                frame = (parse_nav if window.active else recent_nav)(
                    response.content, symbol, start, end
                )
            except (ValueError, KeyError, TypeError, OverflowError, httpx.HTTPError) as exc:
                failed[symbol] = str(exc)[:140]
                if not count and len(failed) >= 8:
                    raise SourceUnavailableError(str(failed)) from exc
                continue
            write_fetched(
                config,
                run_id,
                "fund_nav",
                frame,
                source="eastmoney",
                batch_id=symbol[:6],
                raw_payload=response.content,
                url=url,
                request_params=params,
            )
            count += frame.height
    if not count:
        raise SourceUnavailableError(f"No usable fund NAV: {failed}")
    result = {
        "rows_read": count,
        "rows_written": count,
        "failed_symbols": failed,
        "requested": len(symbols),
        "metrics": {"nav_directory": directory, "nav_as_of": as_of.isoformat() if as_of else None},
    }
    if failed:
        result.update(status="degraded", coverage_status="partial", reason_code="coverage_limited")
    return result
