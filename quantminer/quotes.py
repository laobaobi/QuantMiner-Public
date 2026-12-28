"""Market details and alignment. No automatic extension of missing bars."""

from datetime import date, timedelta, datetime
from pydantic import Field
import numpy as np
from quantminer.data import canonical
from quantminer.runtime import HOME, SH, sql_rows, atomic, read
from quantminer.versions import reader, manifest
from quantminer.spec import Strict, Pool
from quantminer.monitor import clean
from quantminer.series import date_seen

REVISION_SEEN = date_seen(["fetched_at", "observed_at", "source_published_at", "available_at"])


class CompareSymbols(Strict):
    symbols: list[str] = Field(min_length=2, max_length=6)


def compare_symbols(req):
    codes = Pool(symbols=req.symbols).symbols
    if len(codes) != len(req.symbols):
        raise ValueError("比较标的不能重复")
    doc = manifest()
    end = date.fromisoformat(doc["content"]["as_of"])
    from quantminer.partitions import Window

    with reader(
        doc["version"],
        ["daily_bars", "adj_factors"],
        window=Window(end - timedelta(days=366), end, tuple(codes)),
    ) as db:
        rows = db.execute(
            """select b.trade_date, list(b.close*a.factor order by b.symbol) as prices
            from daily_bars b join adj_factors a using(symbol,trade_date)
            where b.symbol in (select unnest(?)) and b.trade_date between ? and ?
              and b.volume>0 and b.close>0 and a.factor>0 and a.adjust_type='hfq'
            group by b.trade_date having count(distinct b.symbol)=? and count(*)=? order by 1""",
            [codes, end - timedelta(days=366), end, len(codes), len(codes)],
        ).fetchall()
    if len(rows) < 3:
        raise ValueError("共同有效交易日不足 3 天")
    values = np.array([v for d, v in rows], dtype=float)
    norm = values / values[0] - 1
    with np.errstate(all="ignore"):
        corr = np.corrcoef((values[1:] / values[:-1] - 1).T)
    return clean(
        {
            "dates": [str(d) for d, v in rows],
            "series": [{"symbol": s, "values": norm[:, i].tolist()} for i, s in enumerate(codes)],
            "matrix": [
                {"name": s, **dict(zip(codes, corr[i].tolist(), strict=True))}
                for i, s in enumerate(codes)
            ],
        }
    )


def security(code):
    code = canonical(code)
    if not code.endswith((".SH", ".SZ")):
        raise ValueError("只支持沪深证券")
    doc = manifest()
    day = doc["content"]["as_of"]
    result = {"version": doc["version"], "as_of": day}
    with reader(
        doc["version"],
        ["financial_statement_items", "fund_nav", "valuation_metrics", "announcement_index"],
    ) as db:
        result["values"] = sql_rows(
            db,
            """select trade_date,pe_ttm,pb,ps_ttm,total_mv,float_mv,total_mv_basis,
                 float_mv_basis,shares_as_of,source,timezone('Asia/Shanghai',fetched_at)::date as collected_on
                 from valuation_metrics where symbol=? and trade_date<=? and collected_on<=?
                 and (shares_as_of is null or shares_as_of<=?) order by trade_date desc limit 250""",
            [code, day, day, day],
        )
        result["nav"] = sql_rows(
            db,
            """select nav_date,nav,source,timezone('Asia/Shanghai',fetched_at)::date as collected_on
                 from fund_nav where symbol=? and nav_date<=? and collected_on<=?
                 order by nav_date desc limit 250""",
            [code, day, day],
        )
        result["finance"] = sql_rows(
            db,
            f"""select report_period,statement_type,item_code,item_value,announce_date,
                 vintage_kind,observed_at,greatest(announce_date,{REVISION_SEEN}) as available_on
                 from financial_statement_items
                 where symbol=? and announce_date<=? and available_on<=?
                   and observed_at is not null and fetched_at is not null
                 order by announce_date desc,report_period desc,statement_type,item_code limit 1200""",
            [code, day, day],
        )
        result["news"] = sql_rows(
            db,
            f"""select announce_date,title,category,url,source,
                 greatest(announce_date,{REVISION_SEEN}) as available_on from announcement_index
                 where symbol=? and announce_date<=? and available_on<=?
                   and observed_at is not null and fetched_at is not null
                 order by announce_date desc,announcement_id limit 100""",
            [code, day, day],
        )
    return clean(result)


def minute_audit():
    doc = manifest()
    day = doc["content"]["as_of"]
    path = HOME / "monitor" / ("minute-audit-" + doc["version"] + ".json")
    cached = read(path)
    if cached:
        return cached
    result = {}
    from quantminer.partitions import Window

    stamp = date.fromisoformat(day)
    with reader(
        doc["version"],
        ["daily_bars", "minute_bars", "minute_bars_5m", "trading_status"],
        window=Window(stamp, stamp),
    ) as db:
        for table, n, key in [("minute_bars", 240, "1m"), ("minute_bars_5m", 48, "5m")]:
            rows = sql_rows(
                db,
                f"""with bars as (
                    select symbol,count(*) as n,count(distinct bar_time) as uniq,
                    sum(volume) as minute_volume,sum(amount) as minute_amount,
                    min(bar_time) as first_bar,max(bar_time) as last_bar
                    from {table} where trade_date=$day group by symbol
                ),dl as (select symbol,volume,amount from daily_bars where trade_date=$day)
                select coalesce(b.symbol,d.symbol) as code,b.n,b.uniq,t.status,b.first_bar,b.last_bar,
                    d.volume as day_volume,b.minute_volume,
                    case when b.symbol is null then '缺分钟线'
                         when d.symbol is null then '缺对应日线'
                         when t.status='suspended' then '停牌'
                         when d.volume=0 then '日线零成交'
                         when n<>uniq then '重复时间'
                         when n<$n then '有成交但少根'
                         when n>$n then '超长'
                         when b.minute_volume<>d.volume then '成交量有差异'
                         else '一致' end as issue,
                    (b.minute_volume-d.volume)/nullif(d.volume,0) as volume_gap,
                    (b.minute_amount-d.amount)/nullif(d.amount,0) as amount_gap
                from bars b full join dl d using(symbol)
                left join trading_status t on t.symbol=coalesce(b.symbol,d.symbol) and t.trade_date=$day
                order by abs(volume_gap) desc nulls last,code""",
                {"day": day, "n": n},
            )
            counts = {}
            for r in rows:
                counts[r["issue"]] = counts.get(r["issue"], 0) + 1
            result[key] = {
                "counts": counts,
                "total": len(rows),
                "short": sum(0 < (r["n"] or 0) < n for r in rows),
                "short_with_trades": sum(
                    0 < (r["n"] or 0) < n and bool(r["day_volume"]) for r in rows
                ),
                "amount_gt_1pct": sum(abs(r["amount_gap"] or 0) > 0.01 for r in rows),
                "volume_gt_1pct": sum(abs(r["volume_gap"] or 0) > 0.01 for r in rows),
                "rows": [
                    r for r in rows if r["issue"] != "一致" or abs(r["amount_gap"] or 0) > 0.01
                ],
            }
    result = clean(result)
    atomic(path, result)
    return result


def events(term, kind):
    """Candidate reading list. A title does not establish that an event will occur."""
    doc = manifest()
    day = datetime.fromisoformat(doc["created"]).astimezone(SH).date()
    if kind == "announcements":
        name = "announcement_index"
        sql = f"""select announce_date as day,title,category as label,symbol,announcement_id as id,
             greatest(announce_date,{REVISION_SEEN}) as available_on
           from announcement_index where announce_date<=? and available_on<=?
           and observed_at is not null and fetched_at is not null
           and contains(lower(coalesce(title,'')||' '||coalesce(symbol,'')),lower(?))
           order by announce_date desc,announcement_id limit 120"""
    elif kind == "news":
        name = "flash_news_wire"
        sql = """select publish_date as day,coalesce(nullif(title,''),left(summary,90)) as title,
             wire_source as label,related_symbols as symbol,wire_id as id,
             greatest(publish_date,timezone('Asia/Shanghai',fetched_at)::date) as available_on
             from flash_news_wire where publish_date<=? and available_on<=? and fetched_at is not null
             and contains(lower(coalesce(title,'')||' '||coalesce(summary,'')),lower(?))
             order by publish_date desc,publish_time desc,wire_id limit 120"""
    else:
        raise ValueError("未知事件来源")
    with reader(doc["version"], [name]) as c:
        return clean(sql_rows(c, sql, [day, day, term.strip()]))
