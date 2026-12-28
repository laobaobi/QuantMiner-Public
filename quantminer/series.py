"""Read-only, date-bounded pages on one immutable research release.

The server and Python share these inputs. No table name, column, predicate or
path supplied by a client is ever interpolated into a SQL statement.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

import polars as pl
from pydantic import Field, field_validator, model_validator

from quantminer.data import canonical
from quantminer.partitions import Window
from quantminer.runtime import digest
from quantminer.spec import Strict
from quantminer.universe import require_trading_scope
from quantminer.versions import ARCHIVED, manifest, reader

INTRADAY = {"1m": 1, "5m": 5, "15m": 15, "30m": 30, "60m": 60}
CALENDAR = {"1w": "week", "1mo": "month", "1q": "quarter", "1y": "year"}
FREQUENCIES = ("1d", *CALENDAR, *INTRADAY)
COMMON_PRICE = ["symbol", "trade_date", "open", "high", "low", "close", "volume", "amount"]
MAX_ROWS = 250_000
DAILY_LIMIT = 5600


@dataclass(frozen=True)
class Source:
    day: str
    primary: str
    selected: str
    key: str = "symbol"
    daily: bool = False
    revision: bool = False


# Only fields required for research. No external URLs, raw documents or paths.
TABLES = {
    "instruments": Source(
        "list_date", "symbol", "symbol name exchange asset_type list_date delist_date"
    ),
    "trading_calendar": Source(
        "trade_date", "trade_date", "trade_date is_trading", key="", daily=True
    ),
    "trading_status": Source(
        "trade_date",
        "symbol trade_date",
        "symbol trade_date is_trading status risk_warning",
        daily=True,
    ),
    "adj_factors": Source(
        "trade_date",
        "symbol trade_date adjust_type",
        "symbol trade_date adjust_type factor",
        daily=True,
    ),
    "valuation_metrics": Source(
        "trade_date",
        "symbol trade_date",
        "symbol trade_date pe_ttm pb ps_ttm total_mv float_mv total_mv_basis float_mv_basis shares_as_of",
        daily=True,
    ),
    "index_bars": Source(
        "trade_date",
        "symbol trade_date frequency",
        "symbol trade_date frequency open high low close volume amount pre_close",
        daily=True,
    ),
    "corporate_actions": Source(
        "ex_date",
        "symbol ex_date action_type",
        "symbol ex_date action_type payment_date cash_dividend bonus_ratio transfer_ratio split_factor allotment_ratio allotment_price",
        daily=True,
    ),
    "etf_profiles": Source(
        "as_of_date",
        "symbol as_of_date",
        "symbol as_of_date name exchange list_date tracking_index_code tracking_index_name fund_category investment_category eligibility_status classification_basis",
    ),
    "industry_members": Source(
        "as_of_date",
        "symbol as_of_date classification_system industry_code",
        "symbol as_of_date classification_system industry_code industry_name l1_code l1_name l2_code l2_name l3_code l3_name",
    ),
    "financial_statement_items": Source(
        "announce_date",
        "symbol announce_date report_period statement_type item_code consolidation revision_id",
        "symbol announce_date report_period statement_type item_code item_value consolidation revision_id vintage_kind evidence",
        revision=True,
    ),
    "fund_nav": Source("nav_date", "symbol nav_date", "symbol nav_date nav"),
    "fund_metrics": Source(
        "as_of_date",
        "symbol as_of_date",
        "symbol as_of_date shares_date shares nav_date nav exchange",
    ),
    "macro_indicators": Source(
        "obs_date",
        "obs_date indicator_id frequency",
        "obs_date indicator_id frequency value",
        key="",
    ),
    "index_constituents": Source(
        "as_of_date",
        "index_symbol as_of_date symbol",
        "index_symbol symbol as_of_date weight",
        key="index_symbol",
    ),
    "announcement_index": Source(
        "announce_date",
        "symbol announce_date announcement_id revision_id",
        "symbol announce_date announcement_id category title revision_id",
        revision=True,
    ),
    "share_structure": Source(
        "announce_date",
        "symbol announce_date change_date revision_id",
        "symbol announce_date change_date total_shares float_shares free_float_shares change_reason revision_id",
        revision=True,
    ),
    "top_holders": Source(
        "announce_date",
        "symbol announce_date record_date holder_scope holder_rank revision_id",
        "symbol announce_date record_date holder_scope holder_rank holding_shares holding_pct is_institution revision_id",
        revision=True,
    ),
    "fund_flow": Source(
        "trade_date",
        "symbol trade_date",
        "symbol trade_date main_net_inflow super_large_net_inflow large_net_inflow medium_net_inflow small_net_inflow",
    ),
    "flash_news_wire": Source(
        "publish_date",
        "publish_date wire_source wire_id item_hash",
        "publish_date wire_source wire_id item_hash publish_time title importance channel",
        key="",
    ),
}


class SeriesQuery(Strict):
    dataset: str = "prices"
    symbols: list[str] = Field(default_factory=list, max_length=80)
    start: date
    end: date
    as_of: date | None = None
    version: str | None = Field(None, pattern=r"^[a-f0-9]{64}$")
    interval: str = "1d"
    price: Literal["raw", "hfq", "qfq"] = "raw"
    knowledge: Literal["auto", "observed", "reconstructed"] = "auto"
    partial: bool = False
    fields: list[str] = Field(default_factory=list, max_length=40)
    last: int | None = Field(None, ge=1, le=10000)
    page_size: int = Field(2000, ge=1, le=10000)
    cursor: str | None = Field(None, pattern="^[0-9]{1,6}-[0-9a-f]{64}$")

    @field_validator("symbols")
    @classmethod
    def codes(cls, values):
        normalized = sorted({canonical(v) for v in values})
        require_trading_scope(normalized)
        return normalized

    @model_validator(mode="after")
    def consistent(self):
        if self.dataset != "prices" and self.dataset not in TABLES:
            raise ValueError("没有开放这个研究数据集")
        if self.dataset in ARCHIVED and not self.version:
            raise ValueError("该数据集已归档，请指定含该表的历史研究版本")
        if self.end < self.start or (self.as_of and self.end > self.as_of):
            raise ValueError("查询起止日和信息截止日顺序无效")
        if not date(1990, 1, 1) <= self.start <= self.end <= date(2099, 12, 31):
            raise ValueError("查询年份须在 1990 至 2099 范围内")
        span = (self.end - self.start).days + 1
        if self.cursor and not self.version:
            raise ValueError("翻页须指定原始数据版本")
        if len(set(self.fields)) != len(self.fields) or any(len(k) > 56 for k in self.fields):
            raise ValueError("字段重复或过长")
        if self.interval not in FREQUENCIES:
            raise ValueError("行情周期未登记")
        if self.dataset == "prices":
            if not self.symbols:
                raise ValueError("行情查询必须指定沪深证券")
            bars = 240 // (1 if self.interval == "1m" else 5) if self.interval in INTRADAY else 1
            if span > DAILY_LIMIT or span * len(self.symbols) * bars > 600_000:
                raise ValueError("单次查询过大，请按时间或证券分段")
        else:
            src = TABLES[self.dataset]
            if self.interval != "1d" or self.price != "raw" or self.partial:
                raise ValueError("周期与价格口径仅适用于行情")
            if not src.key and self.symbols:
                raise ValueError("该数据集不接受证券筛选")
            if src.key and not self.symbols and self.dataset != "instruments" and span > 5:
                raise ValueError("全市场单次最多 5 个自然日")
            if self.dataset == "financial_statement_items" and (
                not self.symbols or len(self.symbols) > 10 or span > 1462
            ):
                raise ValueError("财报单次限制 1 至 10 只证券及四年区间")
            if (
                self.dataset == "instruments"
                and span > 36525
                or self.dataset != "instruments"
                and span > DAILY_LIMIT
            ):
                raise ValueError("请缩小日期范围")
        return self


@dataclass(frozen=True)
class Page:
    frame: pl.DataFrame
    info: dict


def date_seen(fields):
    return "greatest(" + ",".join(f"timezone('Asia/Shanghai',{col})::date" for col in fields) + ")"


def records(q: SeriesQuery, observed: bool):
    src = TABLES[q.dataset]
    fields = src.selected.split()
    limits = [f"{src.day} between ? and ?"]
    params = [q.start, q.end]
    if src.key:
        limits.append(f"right({src.key},3) in ('.SH','.SZ')")
        if q.symbols:
            limits.append(f"{src.key} in (select unnest(?))")
            params.append(q.symbols)
    if q.dataset == "index_constituents":
        limits.append("right(symbol,3) in ('.SH','.SZ')")
    stamped = (
        ["fetched_at", "observed_at", "source_published_at", "available_at"]
        if src.revision
        else ["fetched_at"]
    )
    seen = date_seen(stamped)
    if observed:
        limits.extend(["fetched_at is not null", seen + "<=?"])
        params.append(q.as_of)
        if src.revision:
            limits.append("observed_at is not null")
        if q.dataset == "financial_statement_items":
            limits.extend(("vintage_kind='original'", "evidence>=2"))
        if q.dataset == "valuation_metrics":
            limits.append("(shares_as_of is null or shares_as_of<=?)")
            params.append(q.as_of)
    if q.dataset == "index_bars":
        limits.append("frequency='1d'")
    if q.dataset == "share_structure":
        limits.append("change_date<=?")
        params.append(q.as_of)
    if q.dataset == "fund_metrics":
        limits.extend(
            ("(shares_date is null or shares_date<=?)", "(nav_date is null or nav_date<=?)")
        )
        params.extend([q.as_of, q.as_of])
    columns = ", ".join(fields + [seen + " as observed_date", "source"])
    primary = src.primary.split()
    statement = (
        f"select {columns} from {q.dataset} where {' and '.join(limits)} limit {MAX_ROWS + 1}"
    )
    with reader(q.version, [q.dataset]) as db:
        result = db.sql(statement, params=params).pl()
    for column in ("delist_date", "payment_date"):
        if column in result.columns:
            result = result.with_columns(
                pl.when(pl.col(column) <= q.as_of).then(pl.col(column)).alias(column)
            )
    return result, primary


def prices(q: SeriesQuery, observed: bool):
    from quantminer.rollup import aggregate

    minute = q.interval in INTRADAY
    table = (
        "daily_bars" if not minute else "minute_bars" if q.interval == "1m" else "minute_bars_5m"
    )
    needed = [table]
    if q.price != "raw":
        needed.append("adj_factors")
    if q.interval in CALENDAR:
        needed.append("trading_calendar")
    key = ["symbol", "trade_date"]
    window = Window(q.start, q.end, tuple(q.symbols))
    # Reuse the DuckDB engine only for bounded, single-security chart requests.
    chart = bool(q.last and q.last <= q.page_size <= 500 and not q.cursor and len(q.symbols) == 1)
    with reader(q.version, needed, window=window, chart=chart) as db:
        select = ["b." + col for col in COMMON_PRICE]
        if minute:
            select.append("b.bar_time as bar_end")
        else:
            select.append("b.pre_close")
        source = table + " b"
        stamps = ["b.fetched_at"]
        if q.price != "raw":
            source += " left join (select * from adj_factors where adjust_type='hfq') f using(symbol,trade_date)"
            select.append("f.factor")
            stamps.append("f.fetched_at")
        seen = date_seen(stamps)
        clause = (
            (" where " + " and ".join(col + " is not null" for col in stamps) + f" and {seen}<=?")
            if observed
            else ""
        )
        raw = db.sql(
            f"select {','.join(select)} from {source} {clause} limit 600001",
            params=[q.as_of] if observed else [],
        ).pl()
        if raw.height > 600_000:
            raise ValueError("行情原始行数超过查询上限")
        if minute:
            key.append("bar_end")
        if raw.select(key).is_duplicated().any():
            raise ValueError("行情或复权存在重复键")
        raw = raw.sort(key)
        if q.price != "raw":
            if raw.filter(
                (~pl.col("factor").is_finite() | (pl.col("factor") <= 0)).fill_null(True)
            ).height:
                raise ValueError("复权因子不完整，无法可靠生成调整价格")
            ratio = pl.col("factor")
            if q.price == "qfq":
                ratio = ratio / ratio.last().over("symbol")
            # A previous raw close is not comparable with adjusted bars on an ex-date.
            raw = raw.with_columns(
                [(pl.col(k) * ratio).alias(k) for k in ("open", "close", "high", "low")]
            )
            raw = raw.rename({"factor": "hfq_factor"})
            if "pre_close" in raw.columns:
                raw = raw.rename({"pre_close": "raw_pre_close"})
        if q.interval in CALENDAR or q.interval in ("15m", "30m", "60m"):
            sessions = None
            if not minute:
                sessions = db.sql(
                    """select trade_date from trading_calendar where is_trading
                               and trade_date between ? and ? order by 1""",
                    params=[q.start - timedelta(days=366), q.end],
                ).pl()
            raw = aggregate(raw, q.interval, sessions, q.partial, through=q.end)
    return raw, key


def query(request: SeriesQuery | dict, *, all_rows=False) -> Page:
    q = SeriesQuery.model_validate(request)
    doc = manifest(q.version)
    latest = date.fromisoformat(doc["content"]["as_of"])
    if (q.as_of or q.end) > latest:
        raise ValueError(f"研究版本截至 {latest}")
    q = q.model_copy(update={"version": doc["version"], "as_of": q.as_of or q.end})
    observed = q.knowledge == "observed" or (
        q.knowledge == "auto" and q.dataset != "prices" and not TABLES[q.dataset].daily
    )
    key = digest(q.model_dump(mode="json", exclude={"cursor"}))
    pos = 0
    if q.cursor:
        off, token = q.cursor.split("-")
        pos = int(off)
        if token != digest([key, pos]) or pos <= 0 or pos > MAX_ROWS or pos % q.page_size:
            raise ValueError("翻页条件变化，请从第一页重新查询")
    df, primary = prices(q, observed) if q.dataset == "prices" else records(q, observed)
    if df.height > MAX_ROWS:
        raise ValueError("结果超过 25 万行，请分段下载")
    if q.dataset != "prices":
        if df.select(primary).is_duplicated().any():
            raise ValueError("返回行存在重复身份，需核查原表版本")
        df = df.sort(primary, nulls_last=True)
    if q.last is not None:
        df = df.tail(q.last)
    if pos and pos >= df.height:
        raise ValueError("已超过末页")
    if q.fields:
        if any(f not in df.columns for f in q.fields):
            raise ValueError("字段不在查询结果中，可用字段为 " + ", ".join(df.columns))
        # Keep the identity columns even if the request only asks for values.
        df = df.select(list(dict.fromkeys([*primary, *q.fields])))
    if all_rows and pos:
        raise ValueError("全量区间请求不可附带分页游标")
    page = df if all_rows else df.slice(pos, q.page_size)
    stop = pos + page.height
    note = (
        "按统一截止日的上海日末过滤采集及披露时点。历史行可能在业务日后才获知，逐日回测需另按每个决策日筛选。"
        if observed
        else "按冻结版重建，包含后采及可能修订的历史数据，不能据此证明当时已观测。"
    )
    if q.price == "qfq":
        note += " 前复权锚定查询区间内每只证券的最后一条有效行情，区间变更会重算历史价格。"
    return Page(
        page,
        {
            "version": q.version,
            "as_of": str(q.as_of),
            "dataset": q.dataset,
            "key": primary,
            "query": key,
            "knowledge": "observed" if observed else "reconstructed",
            "note": note,
            "columns": {n: str(t) for n, t in page.schema.items()},
            "offset": pos,
            "total": df.height,
            "rows": page.height,
            "next": f"{stop}-{digest([key, stop])}" if stop < df.height else None,
        },
    )
