"""Offline, deterministic walk-through of the public research pipeline.

All instruments, prices and the trading calendar are synthetic. No network,
account credentials, live database or user strategy are needed.
"""

from __future__ import annotations

import argparse
import math
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import duckdb
import polars as pl

from quantminer.factors import momentum

POOLS = ("equity", "bond", "gold")
WINDOW = 10
PERIOD = 5
SESSIONS = 90
CAPITAL = 100_000.0
COLUMNS = ("trade_date", "symbol", "pool", "open", "close", "pre_close", "volume")


@dataclass(frozen=True)
class Costs:
    commission_bps: float = 2.0
    min_commission: float = 1.0
    slippage_bps: float = 1.0
    impact_bps: float = 0.0
    participation: float = 0.05
    execution: str = "open"
    transfer_bps: float = 0.0
    sell_tax_bps: float = 0.0

    def as_of(self, day: date) -> Costs:
        return self


def fixtures(sessions: int = SESSIONS) -> list[tuple]:
    """Construct six fictional series with different turning points."""
    if sessions <= WINDOW + 1:
        raise ValueError("The sample needs a warm-up window and a next session.")
    rows = []
    today = date(2000, 1, 3)
    previous = {}
    i = 0
    while i < sessions:
        if today.weekday() < 5:
            for j, pool in enumerate(POOLS):
                for offset in (0, 1):
                    k = 2 * j + offset
                    symbol = f"SIM{k + 1:02d}.{'SH' if offset == 0 else 'SZ'}"
                    start = previous.get(symbol, 12.0 + k * 3.0)
                    opening = round(start * (1 + 0.002 * math.cos(i * 0.42 + k)), 3)
                    move = (0.007, 0.002, 0.005)[j] * math.sin(i / 5.0 + k * 2.3)
                    close = round(opening * (1 + move), 3)
                    rows.append((today, symbol, pool, opening, close, start, 500_000 + k * 10_000))
                    previous[symbol] = close
            i += 1
        today += timedelta(days=1)
    return rows


def freeze(rows: list[tuple], destination: Path) -> pl.DataFrame:
    """Reject duplicates, invalid prices and incomplete panels before publication."""
    with duckdb.connect(":memory:", config={"threads": 2}) as con:
        con.execute("""
            CREATE TABLE bars(
                trade_date DATE NOT NULL, symbol VARCHAR NOT NULL, pool VARCHAR NOT NULL,
                open DOUBLE NOT NULL, close DOUBLE NOT NULL, pre_close DOUBLE NOT NULL,
                volume BIGINT NOT NULL
            )
        """)
        if not rows:
            raise ValueError("No input")
        con.executemany("INSERT INTO bars VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
        rejected = con.execute("""
            SELECT
                count(*) - count(DISTINCT (trade_date,symbol)) AS duplicates,
                count(*) FILTER (
                    WHERE NOT isfinite(open) OR NOT isfinite(close) OR NOT isfinite(pre_close)
                    OR least(open,close,pre_close) <= 0 OR volume <= 0
                    OR pool NOT IN ('equity','bond','gold')
                ) AS invalid,
                (SELECT count(*) FROM (
                    SELECT trade_date FROM bars GROUP BY 1
                    HAVING count(*) <> 6 OR count(DISTINCT pool) <> 3
                        OR count(*) FILTER (WHERE pool = 'equity') <> 2
                        OR count(*) FILTER (WHERE pool = 'bond') <> 2
                )) AS incomplete,
                (SELECT count(*) FROM (
                    SELECT symbol FROM bars GROUP BY 1
                    HAVING count(DISTINCT pool) <> 1
                        OR count(*) <> (SELECT count(DISTINCT trade_date) FROM bars)
                )) AS unstable
            FROM bars
        """).fetchone()
        if any(rejected):
            raise ValueError(
                f"Validation failed (duplicate, invalid, incomplete, unstable): {rejected}"
            )
        if destination.exists():
            raise FileExistsError(destination)
        data = con.execute("SELECT * FROM bars ORDER BY symbol, trade_date").fetchall()
        frame = pl.DataFrame(data, schema=COLUMNS, orient="row")
        frame.write_parquet(destination, compression="zstd")
        reread = con.read_parquet(str(destination)).order("symbol, trade_date").fetchall()
        if reread != data:
            raise RuntimeError("The frozen input differs from the loaded rows.")
        return pl.DataFrame(reread, schema=COLUMNS, orient="row")


def score(frame: pl.DataFrame) -> pl.DataFrame:
    # There are no corporate actions in this example.
    return (
        frame.sort("symbol", "trade_date")
        .with_columns(pl.col("close").alias("adj_close"))
        .with_columns(momentum(WINDOW).over("symbol").alias("score"))
        .sort("trade_date", "pool", "symbol")
    )


def select(cross_section: list[dict]) -> dict[str, str]:
    """Use the last available close. Break score ties by symbol."""
    chosen = {}
    for pool in POOLS:
        group = [r for r in cross_section if r["pool"] == pool and r["score"] is not None]
        if group:
            chosen[pool] = min(group, key=lambda r: (-r["score"], r["symbol"]))["symbol"]
    return chosen


def allocate(chosen: dict[str, str], weights: tuple[float, ...]) -> dict:
    if len(weights) != len(POOLS) or not all(math.isfinite(w) and w >= 0 for w in weights):
        raise ValueError("Provide three nonnegative weights.")
    if not math.isclose(sum(weights), 1.0, abs_tol=1e-12, rel_tol=0):
        raise ValueError("Weights must sum to 1.")
    return {chosen[p]: {"weight": w} for p, w in zip(POOLS, weights) if p in chosen}


def simulate(frame: pl.DataFrame, weights: tuple[float, ...], costs: Costs):
    """Use the same Account implementation as the research engine."""
    from quantminer.execution import Account

    grouped = frame.partition_by("trade_date", maintain_order=True)
    if not grouped:
        raise ValueError("Missing sessions")
    settings = SimpleNamespace(
        start=frame["trade_date"].min(),
        end=frame["trade_date"].max(),
        capital=CAPITAL,
        costs=costs,
        trade_band=0.0,
        drawdown_stop=None,
        confirmed_etf_status=True,
        exclude_st=True,
    )
    groups = dict(frame.select("symbol", "pool").unique().sort("symbol").iter_rows())
    account = Account(settings, groups)
    selections = []
    for i, section in enumerate(grouped):
        rows = section.to_dicts()
        day = rows[0]["trade_date"]
        bars = {
            r["symbol"]: {
                **r,
                "status": "normal",
                "is_trading": True,
                "risk_warning": False,
                "factor": 1.0,
                "high": max(r["open"], r["close"]) + 0.05,
                "low": min(r["open"], r["close"]) - 0.05,
            }
            for r in rows
        }
        account.advance(day, bars, {}, {})
        if i >= WINDOW and (i - WINDOW) % PERIOD == 0 and i + 1 < len(grouped):
            chosen = select(rows)
            selections.append((day, chosen))
            account.target(day, allocate(chosen, weights), bars)
    if not account.fills or account.pending or any(x["signal"] >= x["date"] for x in account.fills):
        raise RuntimeError("Execution timing check failed.")
    net = math.fsum(x["pnl"] for x in account.ledger)
    if not math.isclose(net, account.daily[-1]["cumulative"], abs_tol=1e-6):
        raise RuntimeError("Positions did not reconcile to account equity.")
    return account, selections


def run():
    # vn.py inspects a .vntrader folder on import. Keep the demo in its own
    # working directory so it never picks up the operator's home settings.
    from contextlib import chdir

    with TemporaryDirectory(prefix="qm-demo-") as tmp, chdir(tmp):
        Path(".vntrader").mkdir()
        frame = score(freeze(fixtures(), Path("bars.parquet")))
        even, a = simulate(frame, (1 / 3, 1 / 3, 1 / 3), Costs())
        tilted, b = simulate(frame, (0.5, 0.3, 0.2), Costs())
        if a != b:
            raise RuntimeError("Selections differ between allocations.")
        return frame.height, a, {"equal": even, "tilted": tilted}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, help="Write a new local HTML report.")
    args = parser.parse_args()
    count, selections, reports = run()
    print(f"Synthetic only | {count} rows | {SESSIONS} sessions | {len(selections)} signals")
    for name, account in reports.items():
        print(
            f"{name:>7} | fills {len(account.fills):>3} | net {account.daily[-1]['cumulative']:>9.2f}"
            f" | fees {sum(row['fees'] for row in account.daily):>7.2f}"
            f" | drawdown {min(row['drawdown'] for row in account.daily):>7.2%}"
        )
    if args.report:
        from report import render

        if args.report.suffix.lower() != ".html":
            parser.error("--report must name a new .html file")
        with args.report.open("x", encoding="utf-8") as file:
            file.write(render(reports, selections))


if __name__ == "__main__":
    main()
