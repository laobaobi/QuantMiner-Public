"""Data centre views. Use signed-off dates, never fill a missing count with a guess."""

from datetime import date, timedelta
from hashlib import sha256
from functools import lru_cache
import threading
import time
from collections import defaultdict
import psutil
import os
import math

from quantminer.runtime import AIR, HOME, LAKE, STATE, read, atomic, sql_rows, now
from quantminer import store, classification
from quantminer.versions import reader, manifest, CURRENT, OBJECTS
from quantminer.inventory import DATES, LIMITS
from quantminer.spec import INDICES, POOL_NAMES
from quantminer.factors import FIELDS, OPS, catalog

LABELS = {
    "instruments": "沪深证券主表",
    "trading_calendar": "交易日历",
    "daily_bars": "日线行情",
    "adj_factors": "后复权因子",
    "minute_bars": "1 分钟行情",
    "minute_bars_5m": "5 分钟行情",
    "trading_status": "交易与风险状态",
    "corporate_actions": "公司行为",
    "etf_profiles": "ETF 分类快照",
    "industry_members": "历史行业成员",
    "valuation_metrics": "估值指标",
    "index_bars": "基准指数",
    "fund_nav": "基金净值",
    "fund_metrics": "基金份额",
    "financial_statement_items": "财报明细",
    "share_structure": "股本变动",
    "macro_indicators": "宏观经济",
    "index_constituents": "指数成分",
    "announcement_index": "公告索引",
    "fund_flow": "资金流",
    "flash_news_wire": "市场快讯",
}
CLOCK = {
    **DATES,
    "daily_bars": "trade_date",
    "adj_factors": "trade_date",
    "trading_calendar": "trade_date",
    "minute_bars": "trade_date",
    "minute_bars_5m": "trade_date",
    "instruments": "list_date",
}
LIMITS_CN = {
    "fund_flow": "东方财富最近收盘日快照，从首次采集累积。更早日期无法回补，中、小单分项为空。",
    "flash_news_wire": "按自然日显示，含周末。当时能否使用须另核对首次采集时间，覆盖条数不代表新闻全量。",
    "valuation_metrics": "历史估值可能含交易日后披露的股本或修订，部分退市证券无估值。可在实验中选择仅当日采集。",
    "adj_factors": "冻结版本的历史后复权序列可能经历修订。成交按原始价格核算。",
    "industry_members": "行业因子按东财一级分类的业务日与采集日较晚者启用，最多沿用 7 天。",
    "index_constituents": "仅限已知成员与生效日，不外推当前成分。",
    "financial_statement_items": "需按披露及观测时点过滤，修订记录不能倒填。",
    "fund_nav": "净值所属日不等于公告可用日。",
    "etf_profiles": "从目录首次观测起使用，不作为全部上市历史。",
    "corporate_actions": "除权日不等于派息到账日。",
    "trading_status": "状态缺失不视作正常。",
    "minute_bars": "记录数不直接代表分钟完整率。",
    "minute_bars_5m": "按 5 分钟结束时点记录。",
}


def clean(data):
    if isinstance(data, dict):
        return {k: clean(v) for k, v in data.items()}
    if isinstance(data, (list, tuple)):
        return [clean(x) for x in data]
    if isinstance(data, float) and not math.isfinite(data):
        return None
    return data


class Moment:
    """One very short-lived sample per service. Never cache user queries or roles."""

    def __init__(self, seconds):
        self.seconds = seconds
        self.guard = threading.Lock()
        self.stamp = 0
        self.key = None
        self.value = None

    def read(self, key, make):
        with self.guard:
            if key != self.key or self.stamp <= time.monotonic():
                self.value = make()
                self.key = key
                self.stamp = time.monotonic() + self.seconds
            return self.value


machine = Moment(0.9)
airflow = Moment(0.9)
dashboard = Moment(1.2)
action_list = Moment(300)
fund_list = Moment(300)
index_list = Moment(300)


def _current_review(version, cache, tables, analyze):
    if not version or version != manifest()["version"]:
        raise ValueError("研究版本已变化，请刷新质量检查")

    def build():
        day = manifest(version)["content"]["as_of"]
        with reader(version, tables) as db:
            db.execute("set threads=2")
            return {"version": version, **analyze(db, day)}

    return cache.read(version, build)


def action_exceptions(version):
    from quantminer.action_coverage import gaps
    from quantminer.action_evidence import explain

    return _current_review(
        version,
        action_list,
        ["daily_bars", "adj_factors", "corporate_actions"],
        lambda db, day: explain(db, gaps(db, day)),
    )


def fund_review(version):
    from quantminer.fund_review import reconcile

    return _current_review(
        version, fund_list, ["etf_profiles", "fund_nav", "daily_bars", "trading_status"], reconcile
    )


def index_review(version):
    from quantminer.index_review import reconcile

    return _current_review(
        version,
        index_list,
        ["index_constituents", "instruments"],
        lambda db, day: reconcile(db, day, version),
    )


def flow():
    return airflow.read(None, _flow)


def _daily_schedule(dags, sample, enabled):
    """Describe the existing scheduler. Do not infer readiness from yesterday's result."""
    dag = next((row for row in dags if row["dag_id"] == "example_daily"), None)
    due = (dag or {}).get("next_dagrun_create_after")
    heartbeat, checked = sample["heartbeat"], sample["checked"]
    if not dag or dag.get("is_stale") or dag.get("has_import_errors"):
        state = "unavailable"
    elif dag["is_paused"]:
        state = "paused"
    elif not enabled:
        state = "disarmed"
    elif not heartbeat or not timedelta(0) <= checked - heartbeat <= timedelta(seconds=90):
        state = "stale"
    elif not due:
        state = "no_date"
    elif checked - due > timedelta(minutes=5):
        state = "late"
    else:
        state = "scheduled"
    return {"state": state, "next": due, "heartbeat": heartbeat, "checked": checked}


def _receipt_details(data):
    """Expose coverage totals only. An older run may have neither receipt."""
    result = {}
    removals = data.get("delistings")
    if isinstance(removals, dict) and removals.get("status") in ("current", "pending"):
        result["delistings"] = {
            k: removals.get(k)
            for k in (
                "status",
                "directory",
                "observed",
                "identities",
                "discovery_pending",
                "missing_events",
                "attempted_events",
                "added_events",
                "pending_events",
                "conflicts",
                "source_failures",
            )
        }
    pay = data.get("payment_dates")
    if isinstance(pay, dict) and pay.get("status") in ("current", "pending", "complete"):
        result["payments"] = {
            k: pay.get(k)
            for k in (
                "start",
                "end",
                "status",
                "missing_symbols",
                "attempted_symbols",
                "captured_symbols",
                "requested_events",
                "matched_events",
                "unresolved_events",
                "applied",
            )
        }
    for group in data.get("groups", []):
        for step in group.get("results", []):
            if step.get("step") != "fund_nav":
                continue
            metrics = step.get("metrics") or {}
            failed = step.get("failed_symbols")
            count = len(failed) if isinstance(failed, (list, dict)) else None
            result["nav"] = {
                "origin": metrics.get("nav_directory"),
                "as_of": metrics.get("nav_as_of"),
                "requested": step.get("requested"),
                "failed": count,
            }
    return result


def _flow():
    with store.db() as c:
        runs = c.execute("""select d.run_id,d.dag_id,d.run_type,d.state,d.start_date,d.end_date,
            (select jsonb_object_agg(task_id,t.state order by t.try_number) from public.task_instance t
                where t.run_id=d.run_id and t.dag_id=d.dag_id) as steps
            from (
                (select * from public.dag_run where dag_id='example_daily' order by id desc limit 16)
                union all
                (select * from public.dag_run where dag_id='example_acceptance' order by id desc limit 4)
            ) d order by d.id desc""").fetchall()
        active = c.execute("""
            select dag_id, is_paused, is_stale, has_import_errors, next_dagrun_create_after
            from public.dag where dag_id in ('example_daily','example_acceptance')
        """).fetchall()
        sample = c.execute("""
            select clock_timestamp() as checked, max(latest_heartbeat) as heartbeat
            from public.job where job_type='SchedulerJob' and state='running' and end_date is null
        """).fetchone()
    schedule = _daily_schedule(active, sample, (AIR / "enabled").is_file())
    for run in runs:
        run["receipt"] = receipt_id(run)
    return {"runs": runs, "dags": active, "schedule": schedule}


def receipt_id(run):
    """Same key as airflow/dags/quantminer.py sync. Never infer a DAG from mtime."""
    return sha256((run["dag_id"] + ":" + run["run_id"]).encode()).hexdigest()[:24]


def production_runs():
    return {receipt_id(r): r for r in flow()["runs"] if r["dag_id"] == "example_daily"}


def last_quality(day, runs):
    """Scope the evidence to a formal run on the given data day."""
    reports = defaultdict(list)
    for path in (AIR / "quality").glob(f"{day}-*.json"):
        key, mark, seq = path.stem[len(str(day)) + 1 :].partition("-")
        if key in runs and mark and seq.isdecimal():
            reports[key].append((int(seq), path))
    for key, run in runs.items():
        if not reports[key]:
            continue
        receipt = read(AIR / "reports" / (key + ".json"), {})
        if not receipt or receipt.get("audit_only"):
            continue
        evidence = read(max(reports[key])[1], {})
        if (
            evidence.get("date") == str(day)
            and evidence.get("run") == key
            and evidence.get("state") in ("passed", "blocked")
        ):
            return {
                **evidence,
                "run_id": run["run_id"],
                "gate": (run.get("steps") or {}).get("quality_gate"),
            }
    return {}


def receipts(runs):
    result = []
    for key, run in runs.items():
        f = AIR / "reports" / (key + ".json")
        data = read(f, {})
        if not data.get("groups") or data.get("audit_only"):
            continue
        groups = []
        for g in data["groups"]:
            if "run_id" not in g and g.get("status") != "skipped":
                continue
            steps = []
            for x in g.get("results", []):
                steps.append(
                    {
                        k: x.get(k)
                        for k in (
                            "step",
                            "status",
                            "elapsed",
                            "rows_read",
                            "rows_written",
                            "reason_code",
                            "coverage_status",
                            "publication_status",
                        )
                    }
                    | {
                        "missing": list(x["failed_symbols"])[:100]
                        if isinstance(x.get("failed_symbols"), dict)
                        else x.get("failed_symbols", 0)
                    }
                )
            groups.append(
                {
                    "name": g.get("group"),
                    "state": g.get("status"),
                    "coverage": g.get("coverage_status"),
                    "steps": steps,
                }
            )
        if any(g["steps"] for g in groups):
            result.append(
                {
                    "key": key,
                    "run_id": run["run_id"],
                    "gate": (run.get("steps") or {}).get("quality_gate"),
                    "time": f.stat().st_mtime,
                    "groups": groups,
                    **_receipt_details(data),
                }
            )
            if len(result) >= 6:
                break
    return result[:6]


def system():
    return machine.read(None, _system)


def _system():
    from quantminer.materialize import stats
    from quantminer.factors import ERRORS

    disk = psutil.disk_usage(str(HOME))
    with store.db() as c:
        workers = c.execute(
            "select name,heartbeat from workers where heartbeat>now()-interval '75 seconds'"
        ).fetchall()
        queued = c.execute("select state,count(*) as n from jobs group by state").fetchall()
    return {
        "factor_cache": stats(),
        "factor_errors": ERRORS,
        "cpu": psutil.cpu_percent(interval=0.08),
        "memory": psutil.virtual_memory()._asdict(),
        "disk": disk._asdict(),
        "cpus": os.cpu_count(),
        "workers": workers,
        "tasks": queued,
        "time": now(),
        "network": psutil.net_io_counters()._asdict(),
    }


def sources():
    found = []
    for f in sorted((LAKE / "meta/source_health/passive/local").glob("*.json")):
        r = read(f, {})
        found.append(
            {k: r.get(k) for k in ("source", "dataset", "validated_at", "rows", "sample_kind")}
        )
    return found


def dates(db, day, n):
    return [
        x[0]
        for x in db.execute(
            """select trade_date from trading_calendar where is_trading
        and trade_date<=? order by trade_date desc limit ?""",
            [day, n],
        ).fetchall()
    ][::-1]


def first_etf_session(db, day):
    """Earliest usable directory date, without retrospectively filling gaps."""
    return db.execute(
        """
        with complete as (
            select as_of_date, max(timezone('Asia/Shanghai',fetched_at)::date) as last_observed
            from etf_profiles where as_of_date<=? group by as_of_date
            having count(fetched_at)=count(*)
        )
        select min(trade_date) from trading_calendar join complete
          on trade_date>=greatest(as_of_date,last_observed) and trade_date<=as_of_date+7
        where is_trading and trade_date<=?""",
        [day, day],
    ).fetchone()[0]


def visibility(db, day, tables):
    """Count as-of observations using the exact same logic as the research panel."""
    from quantminer import features
    import polars as pl

    results = []
    if "corporate_actions" in tables:
        total, known = db.execute(
            """select count(*),count(*) filter(where payment_date>=ex_date and length(trim(payment_source))>0)
              from corporate_actions where ex_date<=? and action_type='cash_dividend'
              and cash_dividend>0""",
            [day],
        ).fetchone()
        results.append(
            {
                "item": "分红支付证据",
                "count": known,
                "total": total,
                "unit": "条事件",
                "note": "截至版本日有有效支付日及来源的现金分红。未到期或证据不足时只记应收。",
            }
        )
    etf, total = db.execute(
        """select count(*) filter(where t.status='normal' and t.is_trading), count(*)
        from daily_bars b join _inventory_types i on i.symbol=b.symbol
        left join trading_status t on t.symbol=b.symbol and t.trade_date=b.trade_date
        where b.trade_date=? and b.volume>0 and i.kind='etf'""",
        [day],
    ).fetchone()
    results.append(
        {
            "item": "ETF 交易状态",
            "count": etf,
            "total": total,
            "unit": "只 ETF",
            "note": "当日有成交的 ETF 中有明确正常交易标记的数量。缺标记时可选严格排除。",
        }
    )
    features_in = tables.keys() & {
        "fund_flow",
        "industry_members",
        "financial_statement_items",
        "valuation_metrics",
        "adj_factors",
    }
    if not features_in:
        return results
    db.execute(
        "create temp table scope as select distinct symbol from daily_bars join instruments using(symbol) where trade_date=? and volume>0 and asset_type='stock'",
        [day],
    )
    bars = db.sql("select symbol, ?::date as trade_date from scope", params=[day]).pl()

    def append(title, data, valid, note):
        n = data.filter(valid)["symbol"].n_unique()
        results.append(
            {"item": title, "count": n, "total": bars.height, "unit": "只 A 股", "note": note}
        )

    if "valuation_metrics" in tables:
        from quantminer.panel import valuation_projection

        projection = valuation_projection(["total_mv", "pb", "pe_ttm"], "observed")
        data = db.sql(
            f"""select v.symbol,{projection} from valuation_metrics v
            semi join scope using(symbol) where v.trade_date=?""",
            params=[day],
        ).pl()
        append(
            "当日采集总市值",
            data,
            pl.col("total_mv").is_finite() & (pl.col("total_mv") > 0),
            "限上海当日采集、供应商直接报告的正市值。历史重建和估算值不计入。",
        )
        append(
            "当日采集 PE 与 PB",
            data,
            pl.col("pe_ttm").is_finite() & pl.col("pb").is_finite(),
            "两个字段都有当日采集值，包括非正值。具体因子可另要求为正。",
        )
    if "adj_factors" in tables:
        data = db.sql(
            """select symbol,factor from adj_factors semi join scope using(symbol)
            where trade_date=? and adjust_type='hfq' and timezone('Asia/Shanghai',fetched_at)::date<=?""",
            params=[day, day],
        ).pl()
        append(
            "后复权因子已采集",
            data,
            pl.col("factor").is_finite() & (pl.col("factor") > 0),
            "仅核对版本日的正因子。历史复权仍按版本重建，不证明当时已知。",
        )
    if "industry_members" in tables:
        data = features.lagged(
            bars, features.classifications(db, day, day), ["sector"], "as_of_date", 7
        )
        append(
            "行业中性化",
            data,
            pl.col("sector").is_not_null(),
            "当时可见的东财一级行业。历史最多沿用 7 天。",
        )
    if "fund_flow" in tables:
        data = features.money_flow(db, day, day)
        append(
            "主力净流入",
            data,
            pl.col("main_net_inflow").is_finite(),
            "以实际采集后的首个交易日为准，不能回填到此前决策。",
        )
    if "financial_statement_items" in tables:
        data = features.accounts(db, day, day)
        for title, category, columns in (
            ("流动比率", "balance", ["current_assets", "current_debt"]),
            ("经营现金流覆盖率", "cashflow", ["operating_in", "operating_out"]),
        ):
            paired = features.lagged(
                bars,
                data.filter(pl.col("statement_type") == category),
                columns,
                "announce_date",
                180,
            )
            append(
                title,
                paired,
                pl.col(columns[0]).is_finite() & (pl.col(columns[1]) > 0),
                "同一报告期原始合并报表，公告不超过 180 天，分母为正。历史重建值不参与。",
            )
    return results


def index_warehouse(version, progress=lambda *a: None):
    info = manifest(version)
    day = date.fromisoformat(info["content"]["as_of"])
    path = HOME / "monitor" / (info["version"] + ".json")
    rows = []
    with reader(version) as db:
        sessions = dates(db, day, 24)
        for i, (name, label) in enumerate(LABELS.items()):
            if name not in info["content"]["sql"]:
                continue
            progress(int(100 * i / len(LABELS)), label)
            clock = CLOCK[name]
            fields = db.execute("describe " + name).fetchall()
            cols = [r[0] for r in fields]
            count_col = next(
                (s for s in ("symbol", "indicator_id", "wire_source") if s in cols), None
            )
            num = ("count(distinct " + count_col + ")") if count_col else "null"
            summary = sql_rows(
                db,
                f"""select count(*) as rows_total,{num} as entities,
               min({clock}) as first_day,max({clock}) as last_day,
               countif({clock}>?) as future_effective,string_agg(distinct source,', ' order by source) as sources
               from {name}""",
                [day],
            )[0]
            counts = (
                dict(
                    db.execute(
                        f"""select {clock},count(*) from {name}
                 where {clock} between ? and ? group by 1""",
                        [sessions[0], day],
                    ).fetchall()
                )
                if name != "instruments"
                else {}
            )
            row = {
                "name": name,
                "label": label,
                **summary,
                "field": clock,
                "columns": [r[:2] for r in fields],
                "heat": [counts.get(d) for d in sessions],
                "limit": LIMITS_CN.get(name, ""),
                "note": LIMITS.get(name),
            }
            if name == "etf_profiles":
                row["first_observable_session"] = first_etf_session(db, day)
            rows.append(row)
        # The native master groups LOFs together with exchange funds. Market and
        # data pages must use the very same observed directory to distinguish them.
        if {"etf_profiles", "industry_members"} <= set(info["content"]["sql"]):
            types = classification.snapshot(db, day, system="eastmoney", observed=True)
            db.register("_inventory_types", types.select("symbol", "kind", "asset").to_arrow())
        else:
            db.execute("""create temp view _inventory_types as
                select symbol,case when asset_type='stock' then 'stock' else 'unknown' end as kind,
                'unknown' as asset from instruments""")
        split = sql_rows(
            db,
            """select case
                when g.kind='stock' then '沪深 A 股'
                when g.kind='lof' then 'LOF'
                when g.kind='lof_candidate' then 'LOF 待核'
                when g.kind='etf' then case g.asset
                   when 'equity' then '股票 ETF' when 'bond' then '债券 ETF'
                   when 'gold' then '黄金 ETF' when 'commodity' then '商品 ETF'
                   when 'cash' then '货币 ETF' else 'ETF 待归类' end
                when i.asset_type='cdr' then 'CDR · 仅库存'
                else '待核' end as kind,count(distinct b.symbol) as present,
            count(distinct b.symbol) filter(where b.volume>0) as traded
            from daily_bars b join instruments i using(symbol) left join _inventory_types g using(symbol)
            where b.trade_date=? group by 1 order by 2 desc,1""",
            [day],
        )
        minute = sql_rows(
            db,
            """select '5m' as interval_name,count(*) as symbols,countif(n=48) as complete,
            countif(n<48) as short,countif(n>48) as excess,countif(n>k) as duplicates from (
               select symbol,count(*) n,count(distinct bar_time) k from minute_bars_5m where trade_date=? group by 1)
            union all select '1m',count(*),countif(n=240),countif(n<240),countif(n>240),countif(n>k) from (
               select symbol,count(*) n,count(distinct bar_time) k from minute_bars where trade_date=? group by 1)""",
            [day, day],
        )
        from quantminer.action_coverage import event_coverage

        visible = visibility(db, day, info["content"]["sql"])
        coverage = event_coverage(db, day) if "corporate_actions" in info["content"]["sql"] else []
    result = {
        "version": info["version"],
        "day": str(day),
        "visibility": visible,
        "actions": coverage,
        "dates": sessions,
        "tables": rows,
        "split": split,
        "minute": minute,
        "created": now(),
    }
    from quantminer.minute_index import optional

    progress(99, "更新分钟行情的证券索引")
    result["minute_index"] = optional(info["content"])
    atomic(path, result)
    return result


def warehouse():
    item = read(CURRENT)
    if not item:
        raise ValueError("尚未发布研究数据")
    path = HOME / "monitor" / (item["version"] + ".json")
    latest = next((r for r in flow()["runs"] if r["dag_id"] == "example_daily"), {})
    key = (
        item["version"],
        path.stat().st_mtime_ns if path.exists() else None,
        latest.get("run_id"),
        latest.get("state"),
        latest.get("steps"),
    )
    return dashboard.read(key, lambda: _warehouse(item, path))


def _warehouse(item, path):
    panel = read(path)
    if panel and "tables" in panel:
        # A cached panel may still reflect a historical disclosure-only dataset.
        panel = {**panel, "tables": [r for r in panel["tables"] if r["name"] in LABELS]}
    runs = production_runs()
    return {
        "snapshot": item,
        "panel": panel,
        "quality": last_quality(item["as_of"], runs),
        "receipts": receipts(runs),
        "sources": sources(),
        "live_as_of": read(STATE / "inventory/inventory.json", {}).get("as_of"),
    }


def etf_tracking_hints(db):
    """Same-day corroboration for display. Do not replace a missing source field."""
    pairs = db.execute("""
      with refs as (
        select profile_date,tracking_index_code,min(nullif(trim(tracking_index_name),'')) reference_name,
               min(asset) category
        from classes where kind='etf' and nullif(trim(tracking_index_code),'') is not null
        group by profile_date,tracking_index_code
        having count(distinct nullif(trim(tracking_index_name),''))=1 and count(distinct asset)=1
      )
      select c.symbol,r.reference_name from classes c join refs r using(profile_date,tracking_index_code)
      where c.kind='etf' and c.asset=r.category and c.tracking_index_name is null
    """).fetchall()
    return dict(pairs)


def prior_etf_categories(db, day):
    """Display earlier exchange evidence only. It must never assign a research pool."""
    rows = db.execute(
        """
      with complete as (
          select as_of_date from etf_profiles where as_of_date<=? group by as_of_date
          having count(fetched_at)=count(*) and max(timezone('Asia/Shanghai',fetched_at)::date)<=?
      )
      select e.symbol,e.as_of_date,e.investment_category
      from etf_profiles e join complete using(as_of_date) join classes g on e.symbol=g.symbol
      where g.kind='etf' and g.asset is null and e.as_of_date<g.profile_date
        and e.investment_category<>g.investment_category
        and e.tracking_index_code=g.tracking_index_code
      qualify row_number() over(partition by e.symbol order by e.as_of_date desc,e.fetched_at desc)=1
    """,
        [day, day],
    ).fetchall()
    return {s: {"prior_date": d, "prior_category": category} for s, d, category in rows}


@lru_cache(maxsize=2)
def market_path(version):
    return HOME / "monitor" / ("market-em-v5-" + version + ".json")


def market_index(version):
    from quantminer.fund_review import liquidation_notice

    asof = manifest(version)["content"]["as_of"]
    path = market_path(version)
    cached = read(path)
    if cached:
        if (
            not isinstance(cached, dict)
            or cached.get("version") != version
            or cached.get("as_of") != asof
            or not isinstance(cached.get("data"), list)
        ):
            raise ValueError("行情总览与研究版本不匹配")
        return cached
    with reader(
        version,
        [
            "daily_bars",
            "etf_profiles",
            "industry_members",
            "index_bars",
            "trading_calendar",
            "trading_status",
            "valuation_metrics",
        ],
    ) as db:
        days = dates(db, asof, 90)
        groups = classification.snapshot(db, asof, system="eastmoney", observed=True)
        db.register(
            "classes",
            groups.select(
                "symbol",
                "kind",
                "asset",
                "l1_name",
                "industry_date",
                "profile_name",
                "tracking_index_name",
                "tracking_index_code",
                "profile_date",
                "investment_category",
                "subclass",
                "eligibility_status",
                "basis",
                "region",
                "strategy_tag",
            ).to_arrow(),
        )
        prior = prior_etf_categories(db, asof)
        references = etf_tracking_hints(db)
        data = sql_rows(
            db,
            """with b as (
                select symbol,trade_date,open,close,pre_close,volume,amount,lag(close) over(partition by symbol order by trade_date) prev
                from daily_bars where trade_date>=? and trade_date<=?)
             select b.symbol,coalesce(g.profile_name,i.name,b.symbol) as name,i.list_date,
               coalesce(g.kind,'unknown') as kind,coalesce(g.asset,'unknown') as pool,g.l1_name as sector,g.industry_date,
               coalesce(g.tracking_index_name,g.tracking_index_code) as tracking,g.region,
               b.close,b.volume,b.amount,t.status,t.risk_warning,
               b.close/nullif(coalesce(nullif(b.pre_close,0),b.prev),0)-1 as change,v.pe_ttm,v.pb,v.total_mv
               from b left join instruments i using(symbol) left join classes g using(symbol)
               left join trading_status t on b.trade_date=t.trade_date and b.symbol=t.symbol
               left join valuation_metrics v on b.trade_date=v.trade_date and b.symbol=v.symbol
                 and timezone('Asia/Shanghai',v.fetched_at)::date<=b.trade_date
                 and (v.shares_as_of is null or v.shares_as_of<=b.trade_date)
               where b.trade_date=? order by b.amount desc nulls last,b.symbol""",
            [days[-2], days[-1], days[-1]],
        )
        index = sql_rows(
            db,
            """select symbol,trade_date,close,coalesce(nullif(pre_close,0),lag(close) over(partition by symbol order by trade_date)) as prev
             from index_bars where frequency='1d' and trade_date between ? and ? order by symbol,trade_date""",
            [days[0], days[-1]],
        )
        metadata = sql_rows(
            db,
            """select symbol,profile_date,investment_category,subclass,eligibility_status,
                         basis,tracking_index_code,strategy_tag from classes where kind='etf'""",
        )
        details = {row.pop("symbol"): row for row in metadata}
    benchmarks = {}
    for r in index:
        d = benchmarks.setdefault(
            r["symbol"], {"name": INDICES.get(r["symbol"], r["symbol"]), "series": []}
        )
        d["series"].append([str(r["trade_date"]), r["close"]])
        d.update(close=r["close"], change=r["close"] / r["prev"] - 1 if r["prev"] else None)
    sectors = defaultdict(list)
    pools = defaultdict(int)
    for r in data:
        pools[r["pool"]] += 1
        listed = r.pop("list_date")
        if r["kind"] == "etf":
            notice = liquidation_notice(r["symbol"], listed, asof)
            if notice:
                r["liquidation"] = notice
            r.update(details[r["symbol"]])
            r.update(prior.get(r["symbol"], {}))
            reference = references.get(r["symbol"])
            if reference:
                r["tracking_hint"] = reference
                if not r["region"] and ("沪港深" in reference or "沪深港" in reference):
                    r["region"] = "mixed_cn_hk_hint"
        if r["symbol"].startswith("68") and r["kind"] == "stock":
            r["board"] = "科创板"
        if r["change"] is not None and r["volume"] and r["sector"]:
            sectors[r["sector"]].append(r["change"])
    active = [r for r in data if r["pool"] == "stock" and r["volume"] and r["change"] is not None]
    result = clean(
        {
            "as_of": asof,
            "version": version,
            "industry_source": "东方财富",
            "data": data,
            "benchmarks": benchmarks,
            "sectors": [
                {"name": k, "change": sum(v) / len(v), "total": len(v)}
                for k, v in sorted(sectors.items())
            ],
            "pools": dict(pools),
            "breadth": {
                "up": sum(r["change"] > 0 for r in active),
                "down": sum(r["change"] < 0 for r in active),
                "flat": sum(r["change"] == 0 for r in active),
                "amount": sum(r["amount"] or 0 for r in active),
            },
        }
    )
    atomic(path, result)
    return result


def prices(symbol, interval, limit):
    from quantminer.data import canonical

    symbol = canonical(symbol)
    if not symbol.endswith((".SH", ".SZ")):
        raise ValueError("仅支持沪深")
    name = {
        "1d": "daily_bars",
        "idx": "index_bars",
        "1m": "minute_bars",
        "5m": "minute_bars_5m",
    }.get(interval)
    if not name:
        raise ValueError("周期不支持")
    current = read(CURRENT)
    if not current:
        raise ValueError("尚未发布研究版")
    return _prices(current["version"], current["as_of"], symbol, interval, limit, name)


@lru_cache(maxsize=96)
def _prices(version, asof, symbol, interval, limit, name):
    """Use an adaptive window, retrying without the time cutoff for illiquid securities."""
    from quantminer.partitions import Window

    key = "bar_time" if interval.endswith("m") else "trade_date"
    freq = " and frequency='1d'" if interval == "idx" else ""
    day = date.fromisoformat(asof)
    count = {"1m": 240, "5m": 48}.get(interval, 1)
    length = 6 + math.ceil(limit / count * 1.6)
    options = (
        [Window(day - timedelta(days=length), day, (symbol,)), None]
        if interval != "idx"
        else [None]
    )
    for bounds in options:
        with reader(version, [name], window=bounds) as db:
            out = sql_rows(
                db,
                f"""select {key} as stamp,open,close,low,high,volume,amount
              from {name} where symbol=?{freq} and trade_date<=? order by 1 desc limit ?""",
                [symbol, day, limit],
            )
        if len(out) == limit or not bounds:
            return clean(out[::-1])


def dictionary():
    from quantminer.reference_links import factor_key

    items = catalog()
    for item in items:
        item["note_key"] = factor_key(item)
    return {
        "fields": [
            {"key": k, "source": v[0], "title": v[1], "unit": v[2], "note": v[3]}
            for k, v in FIELDS.items()
        ],
        "operators": OPS,
        "factors": items,
        "pools": POOL_NAMES,
        "benchmarks": INDICES,
    }


def query(text):
    """A deliberately small read-only SQL grammar, executed against frozen files only."""
    from sqlglot import parse, exp
    from sqlglot.errors import ParseError

    if len(text) > 6000:
        raise ValueError("查询过长")
    try:
        stmt = parse(text, read="duckdb")
    except ParseError as e:
        raise ValueError("语句解析失败") from e
    if len(stmt) != 1 or not isinstance(stmt[0], exp.Select):
        raise ValueError("仅支持单条 SELECT 查询")
    s = stmt[0]
    tables = set()
    allowed = {
        "count",
        "sum",
        "max",
        "min",
        "avg",
        "round",
        "coalesce",
        "if",
        "nullif",
        "abs",
        "cast",
        "year",
        "month",
        "row_number",
        "dense_rank",
        "rank",
        "lag",
        "lead",
        "date_trunc",
        "timestamp_trunc",
        "length",
        "lower",
        "upper",
        "stddev",
    }
    for t in s.find_all(exp.Table):
        if not isinstance(t.this, exp.Identifier) or t.db or t.catalog or t.name not in LABELS:
            raise ValueError("请使用目录中的数据表")
        tables.add(t.name)
    if not tables or len(tables) > 5 or len(list(s.find_all(exp.Table))) > 5:
        raise ValueError("请选择 1 至 5 张表")
    for f in s.find_all(exp.Func):
        if f.sql_name().lower() not in allowed:
            raise ValueError("函数未开放 " + f.sql_name())
    if s.find(exp.Into) or s.find(exp.Command) or s.find(exp.Placeholder):
        raise ValueError("仅限只读分析")
    generated = s.sql(dialect="duckdb", comments=False)
    with reader(tables=tables) as c:
        c.execute("set threads=2")
        c.execute("set memory_limit='1GB'")
        c.execute("SET allowed_directories = ['" + str(OBJECTS).replace("'", "''") + "/']")
        c.execute("SET enable_external_access=false")
        c.execute("SET lock_configuration=true")
        timer = threading.Timer(9, c.interrupt)
        timer.start()
        try:
            cursor = c.execute("select * from (" + generated + ") as results limit 501")
            result = cursor.fetchall()
            return clean(
                {
                    "columns": [x[0] for x in cursor.description],
                    "rows": result[:500],
                    "truncated": len(result) > 500,
                }
            )
        except Exception as e:
            raise ValueError(
                "查询未完成，请确认字段、聚合和查询范围。" + str(e).splitlines()[0][:130]
            ) from e
        finally:
            timer.cancel()
