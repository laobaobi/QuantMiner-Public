"""End-of-day classifications. No order generation, ranking or capital allocation."""

import argparse
from datetime import date
from pathlib import Path

import duckdb

from quantminer.runtime import LAKE

LOF_ROOT = LAKE.parent / "classification" / "lof"
DB = LAKE / "duckdb" / "cnequity.duckdb"
RULES = Path(__file__).with_name("classification.sql").read_text(encoding="utf-8")


def snapshot(conn, day, *, system="sw", observed=True, with_lof=True):
    """Use only completed snapshots, never the latest row per individual security."""
    if system not in {"sw", "eastmoney"}:
        raise ValueError("Unknown classification system")
    day = date.fromisoformat(str(day))
    result = conn.sql(RULES, params={"day": day, "system": system, "observed": observed}).pl()
    if result["symbol"].n_unique() != result.height:
        raise ValueError("Ambiguous membership in the selected snapshot")
    path = LOF_ROOT / day.isoformat() / "members.parquet"
    if with_lof and path.is_file():
        import polars as pl

        lof = pl.read_parquet(path).select("symbol", pl.col("source").alias("lof_source"))
        result = result.join(lof, on="symbol", how="left", validate="1:1")
        found = pl.col("lof_source").is_not_null()
        if result.filter(found & pl.col("kind").is_in(["stock", "etf"])).height:
            raise ValueError("Conflicting ETF/LOF identities")
        result = result.with_columns(
            pl.when(found).then(pl.lit("lof")).otherwise(pl.col("kind")).alias("kind"),
            pl.coalesce("lof_source", "basis").alias("basis"),
        ).drop("lof_source")
    return result


def pool(conn, day, asset, *, system="sw", observed=True):
    """Research candidates with positive volume. No guarantee of order execution."""
    import polars as pl

    if asset not in {"stock", "equity", "bond", "gold", "cash", "commodity"}:
        raise ValueError("Unsupported pool")
    data = snapshot(conn, day, system=system, observed=observed)
    return data.filter((pl.col("asset") == asset) & pl.col("candidate"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("day", type=date.fromisoformat)
    parser.add_argument("--system", choices=["sw", "eastmoney"], default="sw")
    parser.add_argument("--reconstructed", action="store_true")
    args = parser.parse_args()
    with duckdb.connect(str(DB), read_only=True) as db:
        table = snapshot(db, args.day, system=args.system, observed=not args.reconstructed)
        print("observed_only", not args.reconstructed, "rows", table.height)
        print(table.group_by("kind", "asset").len().sort("kind", "asset"))
        print("industry", table["industry_date"].max(), "profiles", table["profile_date"].max())
