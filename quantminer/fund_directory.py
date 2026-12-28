"""Archive exchange LOF identities outside the managed DaTa lake."""

import argparse
import json
import os
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import duckdb
import polars as pl

from quantminer.classification import DB, LOF_ROOT


def collect(today):
    from cnequity.config import load_config
    from cnequity.datasets.etf_profiles.exchange import (
        SSE_REFERER,
        SSE_URL,
        SZSE_FUNDS_REFERER,
        SZSE_URL,
        _workbook_records,
    )
    from cnequity.sources.exchange import get

    target = LOF_ROOT / today.isoformat()
    if (target / "members.parquet").exists():
        return
    if today != datetime.now(ZoneInfo("Asia/Shanghai")).date():
        raise ValueError("The live exchange directory cannot reconstruct a past snapshot")
    cfg = load_config(Path(os.environ["CNE_CONFIG"]))
    sz = get(
        cfg,
        SZSE_URL,
        params={"SHOWTYPE": "xlsx", "CATALOGID": "1000_lf", "TABKEY": "tab1"},
        referer=SZSE_FUNDS_REFERER,
    )
    sh = get(
        cfg,
        SSE_URL,
        params={
            "isPagination": "true",
            "pageHelp.pageSize": "2000",
            "pageHelp.pageNo": "1",
            "sqlId": "FUND_LIST",
            "fundType": "10",
            "subClass": "",
        },
        referer=SSE_REFERER,
    )
    directory = json.loads(sh)
    rows = directory["result"]
    if int(directory["pageHelp"]["total"]) != len(rows):
        raise ValueError("Shanghai directory incomplete")
    a = [
        (x["fundCode"] + ".SH", x["secNameFull"], "SSE:FUND_LIST:10")
        for x in rows
        if x["fundType"] == "10"
    ]
    b = [
        (x["基金代码"] + ".SZ", x["基金简称"], "SZSE:1000_lf:LOF")
        for x in _workbook_records(sz)
        if x["基金类别"] == "LOF"
    ]
    if not a or not b or len({row[0] for row in a + b}) != len(a + b):
        raise ValueError("LOF directory missing or duplicated")
    frame = pl.DataFrame(a + b, schema=["symbol", "name", "source"], orient="row")
    if not frame["symbol"].str.contains(r"^[0-9]{6}\.(SH|SZ)$").all():
        raise ValueError("Invalid LOF symbol")
    LOF_ROOT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=LOF_ROOT) as d:
        stage = Path(d)
        (stage / "sh.json").write_bytes(sh)
        (stage / "sz.xlsx").write_bytes(sz)
        frame.with_columns(pl.lit(today).alias("as_of_date")).write_parquet(
            stage / "members.parquet"
        )
        stage.rename(target)
    print("LOF", today, len(a), len(b))


def previous_month(day):
    end = day.replace(day=1) - timedelta(days=1)
    return end.replace(day=1), end


def refresh(day, preview):
    start, end = previous_month(day)
    with duckdb.connect(str(DB), read_only=True) as db:
        present = db.execute(
            """select count(*) from industry_members where classification_system='sw'
            and as_of_date between ? and ?""",
            [start, end],
        ).fetchone()[0]
    if not present:
        raise ValueError("缺少上月行业归属，需由独立数据环境补齐后再试。")
    if not preview:
        collect(day)
    print("previous month SW rows before refresh", present)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("day", type=date.fromisoformat)
    parser.add_argument("--preview", action="store_true")
    options = parser.parse_args()
    refresh(options.day, options.preview)
