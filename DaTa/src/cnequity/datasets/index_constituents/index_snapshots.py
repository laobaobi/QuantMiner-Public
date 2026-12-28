# QuantMiner public edition: modified from CNEquity 0.29.0. See DaTa/NOTICE.
"""Dated publisher membership/weight workbooks; weights are ratios, not percent."""

import io
import math
from datetime import date

import polars as pl

from cnequity._lazy import lazy_module
from cnequity.domain.symbols import is_all_a_symbol

pd = lazy_module("pandas")

# None: membership varies (the SSE Composite holds every listed SH share, B
# shares included), so only a floor is checked.
INDEX_COUNTS = {
    "000001.SH": None,
    "000300.SH": 300,
    "000688.SH": 50,
    "399001.SZ": 500,
    "399006.SZ": 100,
}
_MIN_VARIABLE_MEMBERS = 1000
CNI_WEIGHT_URL = "https://www.cnindex.com.cn/sample-detail/download-history"
CSI_ROOT = "https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/file/autofile"


DATASET = "index_constituents"


def snapshot_requests(index_symbol: str):
    if index_symbol not in INDEX_COUNTS:
        raise ValueError(f"unsupported official index snapshot: {index_symbol}")
    code = index_symbol.split(".")[0]
    if index_symbol.endswith(".SZ"):
        return [(CNI_WEIGHT_URL, {"indexcode": code}, True, "cni")]
    return [
        (f"{CSI_ROOT}/{kind}/{code}{kind}.xls", {}, kind == "closeweight", "exchange")
        for kind in ("cons", "closeweight")
    ]


def parse_index_snapshot(payload: bytes, index_symbol: str, *, weights: bool) -> pl.DataFrame:
    if index_symbol not in INDEX_COUNTS:
        raise ValueError("unsupported official index snapshot")
    sheet = pd.read_excel(io.BytesIO(payload))
    if index_symbol.endswith(".SZ"):
        columns = ("日期", "样本代码", None, None, "权重（%）")
    else:
        columns = (
            "日期Date",
            "成份券代码Constituent Code",
            "交易所Exchange",
            "指数代码 Index Code",
            "权重(%)weight",
        )
    day_col, code_col, exchange_col, index_col, weight_col = columns
    required = {c for c in columns[:-1] if c}
    if weights:
        required.add(weight_col)
    expected = INDEX_COUNTS[index_symbol]
    complete = len(sheet) == expected if expected else len(sheet) >= _MIN_VARIABLE_MEMBERS
    if not required <= set(sheet.columns) or not complete:
        raise ValueError("official index workbook has missing columns or incomplete membership")
    rows = []
    for record in sheet.to_dict(orient="records"):
        raw_day = str(record[day_col])
        day = date.fromisoformat(
            raw_day if "-" in raw_day else f"{raw_day[:4]}-{raw_day[4:6]}-{raw_day[6:8]}"
        )
        code = str(record[code_col]).zfill(6)
        if index_col and str(record[index_col]).zfill(6) != index_symbol.split(".")[0]:
            raise ValueError("official workbook identifies a different index")
        exchange = (
            {"上海证券交易所": "SH", "深圳证券交易所": "SZ"}.get(record.get(exchange_col))
            if exchange_col
            else "SZ"
        )
        b_share = index_symbol == "000001.SH" and exchange == "SH" and code.startswith("900")
        if exchange is None or not (is_all_a_symbol(code, exchange) or b_share):
            raise ValueError("official workbook has an unsupported constituent")
        weight = float(record[weight_col]) / 100 if weights else None
        if weights and (not math.isfinite(weight) or not 0 <= weight <= 1):
            raise ValueError("official workbook weight is outside 0..100 percent")
        rows.append(
            {
                "index_symbol": index_symbol,
                "symbol": f"{code}.{exchange}",
                "as_of_date": day,
                "weight": weight,
            }
        )
    frame = pl.DataFrame(
        rows,
        schema={
            "index_symbol": pl.Utf8,
            "symbol": pl.Utf8,
            "as_of_date": pl.Date,
            "weight": pl.Float64,
        },
    )
    if frame["as_of_date"].n_unique() != 1 or frame["symbol"].n_unique() != frame.height:
        raise ValueError("official workbook mixes dates or duplicates constituents")
    if weights and not 0.99 <= frame["weight"].sum() <= 1.01:
        raise ValueError("official workbook weights do not sum to 100 percent")
    return frame


class PartialIndexBooks(RuntimeError):
    """One independent leg is usable. Never promote a monthly file to today's membership."""

    def __init__(self, cause: Exception, *, members=None, weights=None):
        super().__init__(str(cause))
        self.members = members
        self.weights = [] if weights is None else weights


def fetch_official_books(
    index_symbol: str,
    trade_date: date,
    previous_session: date | None,
    *,
    client,
    config=None,
) -> tuple[pl.DataFrame, list[pl.DataFrame]]:
    """The publisher's membership for *trade_date*, and its dated weight books.

    Membership is CSI's current constituent file for CSI indices and CNI's
    adjustment spells expanded to *trade_date* for CNI ones. A CSI file is
    accepted when dated *trade_date* or *previous_session* (it may not have
    been refreshed by the time the daily run reads it) and is recorded on
    *trade_date*. Weight books keep their own month-end date, and only one
    dated on or before *trade_date* is returned. Rows carry their ``source``:
    ``exchange`` for CSI files, ``cni`` / ``cni_weights`` for CNI.
    """
    import httpx

    from cnequity.sources import exchange
    from cnequity.sources.archive import kept_archive

    def get(url, params, lane):
        name = url.rsplit("/", 1)[-1] if lane == "exchange" else "weights"
        return exchange.get(
            config,
            url,
            params=params,
            client=client,
            source=lane,
            # CSI and CNI serve only the current books: keep what they said.
            archive=kept_archive(config, DATASET, source=lane),
            key=f"{DATASET}:{trade_date.isoformat()}:{index_symbol}:{name}",
        )

    errors = (httpx.HTTPError, OSError, ValueError, RuntimeError)
    requests = snapshot_requests(index_symbol)

    def weights_for(members):
        books = []
        for url, params, weighted, lane in requests:
            if not weighted:
                continue
            book = parse_index_snapshot(get(url, params, lane), index_symbol, weights=True)
            day = book["as_of_date"][0]
            if day > trade_date:
                continue
            if day == trade_date:
                # Never stage two distinct books on the same index/date. In
                # particular, a weight file cannot compete with a vendor fallback.
                if members is None:
                    continue
                if set(book["symbol"]) != set(members["symbol"]):
                    raise ValueError(f"{index_symbol}: same-day weights have different members")
            source = "cni_weights" if lane == "cni" else "exchange"
            books.append(book.with_columns(pl.lit(source).alias("source")))
        return books

    if index_symbol.endswith(".SZ"):
        from cnequity.datasets.index_constituents.cni_history import (
            expand_cni_constituents_as_of,
            fetch_cni_index_adjustments,
        )

        try:
            adjustments = fetch_cni_index_adjustments(index_symbol, client=client, config=config)
            members = expand_cni_constituents_as_of(adjustments, [trade_date]).select(
                "index_symbol",
                "symbol",
                "as_of_date",
                pl.lit(None, dtype=pl.Float64).alias("weight"),
            )
            expected = INDEX_COUNTS[index_symbol]
            if members.height != expected:
                raise ValueError(
                    f"{index_symbol}: CNI adjustments give {members.height} members, expected {expected}"
                )
        except errors as cause:
            # CNI history can disappear while the dated month-end file still works.
            try:
                weights = weights_for(None)
            except errors as weight_error:
                raise RuntimeError(
                    f"{cause}; weight book also unavailable: {weight_error}"
                ) from cause
            if weights:
                raise PartialIndexBooks(cause, weights=weights) from cause
            raise
        members = members.with_columns(pl.lit("cni").alias("source"))
        membership_date = trade_date
    else:
        url, params, _, lane = next(r for r in requests if not r[2])
        members = parse_index_snapshot(get(url, params, lane), index_symbol, weights=False)
        membership_date = members["as_of_date"][0]
        if membership_date not in {trade_date, previous_session}:
            raise ValueError(
                f"{index_symbol}: CSI constituent file is dated {membership_date}, not {trade_date}"
            )
        members = members.with_columns(
            pl.lit("exchange").alias("source"), pl.lit(trade_date).alias("as_of_date")
        )

    try:
        return members, weights_for(members)
    except errors as cause:
        # The old previous-session allowance never expands after a partial failure.
        if membership_date != trade_date:
            raise
        raise PartialIndexBooks(cause, members=members) from cause
