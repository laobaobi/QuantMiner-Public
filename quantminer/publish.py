"""Bridge an existing Airflow receipt to the research queue. This never schedules ETL."""

import argparse
from datetime import date
from time import sleep, monotonic
import os
import re
import duckdb
from quantminer import store
from quantminer.runtime import require_data, read, LAKE, AIR
from quantminer.versions import manifest, reader, lock


def anchor(day):
    from cnequity.storage.catalog_bridge import lake_read

    with (
        lock(LAKE.parent / ".writer.lock", shared=True),
        lake_read(LAKE / "lake"),
        duckdb.connect(str(LAKE / "duckdb/cnequity.duckdb"), read_only=True) as c,
    ):
        result = c.execute(
            """select max(trade_date) filter(where is_trading),
            countif(trade_date=? and is_trading is not null) from trading_calendar
            where trade_date<=?""",
            [day, day],
        ).fetchone()
        if not result[0] or result[1] != 1:
            raise ValueError("无法确定收盘交易日期")
        return str(result[0])


def check(day):
    version = manifest()
    if version["content"]["as_of"] != day:
        raise ValueError("研究版本尚未发布到要求的日期")
    with reader(version["version"], ["daily_bars", "trading_calendar"]) as db:
        count = db.execute(
            "select count(*),count(distinct symbol) from daily_bars where trade_date=? and volume>0",
            [day],
        ).fetchone()
        if count[0] == 0 or count[0] != count[1]:
            raise ValueError("日线完整性核验失败")
    return {"version": version["version"], "rows": count[0], "date": day}


def bridge(day, key, timeout=1200):
    require_data()
    if store.SCHEMA != "qm_demo" or os.getenv("QM_TEST_MODE"):
        raise ValueError("测试账户不能发布")
    if not re.fullmatch("[a-f0-9]{24}", key) or not (AIR / "reports" / (key + ".json")).is_file():
        raise ValueError("缺少对应的 Airflow 回执")
    expected = anchor(day)
    if str(day) == expected:
        evidence = list((AIR / "quality").glob(f"{day}-{key}-*.json"))
        if (
            not evidence
            or read(max(evidence, key=lambda f: f.stat().st_mtime)).get("state") != "passed"
        ):
            raise ValueError("该交易日尚无相同回执的研究验收")
    with store.db() as c:
        if not c.execute(
            "select 1 from workers where heartbeat>now()-interval '75 seconds' limit 1"
        ).fetchone():
            raise RuntimeError("研究进程没有心跳")
        attempts = c.execute(
            "select id,state from jobs where kind='freeze' and payload->>'airflow_key'=%s order by created",
            (key,),
        ).fetchall()
    req = "publish-" + key + "-" + str(len(attempts))
    if attempts and attempts[-1]["state"] in ("queued", "running", "succeeded"):
        ident = attempts[-1]["id"]
    else:
        ident = store.queue(
            "freeze",
            {"airflow_key": key, "expected": expected, "title": "收盘研究版 · " + str(day)},
            req,
            0,
        )
    print("Research task", ident, "receipt", key, flush=True)
    until = monotonic() + timeout
    while monotonic() < until:
        run = store.lookup(ident)
        if run["state"] == "succeeded":
            result = check(expected)
            if result["version"] != run["summary"]["version"]:
                raise ValueError("研究指针已变化，请核对发布记录")
            if str(day) == expected:
                from quantminer.paper import schedule_settlements

                result["paper_tasks"] = schedule_settlements(expected, result["version"])
            return result
        if run["state"] not in ("queued", "running"):
            raise RuntimeError(run["error"] or "发布中止")
        sleep(4)
    raise TimeoutError("请核查研究任务 " + ident)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=["check", "publish"])
    p.add_argument("date", type=date.fromisoformat)
    p.add_argument("key", nargs="?", default="")
    args = p.parse_args()
    print(check(anchor(args.date)) if args.mode == "check" else bridge(args.date, args.key))


if __name__ == "__main__":
    main()
