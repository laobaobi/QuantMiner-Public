"""Optional Parquet footer cache for immutable research objects only.

A date bound is a SQL predicate, whether or not the index exists. A whole file
may be excluded only when every row group proves the exclusion. Missing,
unreadable, heterogeneous or unrecognized metadata always falls back to a scan.
No rows, adjusted prices, SQL or paths are read from the cache.
"""

from dataclasses import dataclass
from datetime import date
import os
import re
import json
from functools import lru_cache

from quantminer.runtime import HOME, atomic, digest
from quantminer import minute_index

ELIGIBLE = {
    "daily_bars_including_otc",
    "adj_factors_including_otc",
    "trading_status",
    "valuation_metrics",
    "minute_bars",
    "minute_bars_5m",
}
REF = re.compile(r"'qm:([a-f0-9]{64})'")
DIR = HOME / "partition-index"
ALGORITHM = "parquet-bounds-v2"


@dataclass(frozen=True)
class Window:
    start: date
    end: date
    symbols: tuple[str, ...] = ()

    def __post_init__(self):
        if type(self.start) is not date or type(self.end) is not date or self.end < self.start:
            raise ValueError("扫描日期无效")
        object.__setattr__(self, "_low", self.start.isoformat())
        object.__setattr__(self, "_high", self.end.isoformat())
        if len(self.symbols) > 120 or any(
            not re.fullmatch(r"[0-9]{6}\.(SH|SZ)", x) for x in self.symbols
        ):
            raise ValueError("证券过滤只支持小范围的沪深证券")

    def accepts(self, record):
        lo, hi, first, last = record
        if lo and hi and (hi < self._low or lo > self._high):
            return False
        if self.symbols and first and last:
            return any(first <= code <= last for code in self.symbols)
        return True

    def where(self):
        clause = f"trade_date between date '{self.start}' and date '{self.end}'"
        if self.symbols:
            clause += " and symbol in (" + ",".join("'" + s + "'" for s in self.symbols) + ")"
        return clause


def bounds(meta, column, kind):
    if column not in meta.schema.names or meta.num_row_groups == 0:
        return None, None
    index = meta.schema.names.index(column)
    first = last = None
    for i in range(meta.num_row_groups):
        s = meta.row_group(i).column(index).statistics
        if (
            not s
            or not s.has_min_max
            or type(s.min) is not kind
            or type(s.max) is not kind
            or s.min > s.max
        ):
            return None, None
        if kind is str and any(not re.fullmatch(r"[0-9]{6}\.[A-Z]{2}", k) for k in (s.min, s.max)):
            return None, None
        first = min(first, s.min) if first is not None else s.min
        last = max(last, s.max) if last is not None else s.max
    return str(first), str(last)


def describe(ids):
    import pyarrow.parquet as pq
    from quantminer.versions import object_path

    same = True
    schema = None
    rows = []
    for key in ids:
        meta = pq.read_metadata(object_path(key))
        current = meta.schema.to_arrow_schema().remove_metadata()
        if schema is None:
            schema = current
        elif same:
            same = schema.equals(current)
        rows.append([*bounds(meta, "trade_date", date), *bounds(meta, "symbol", str)])
    return {"uniform": same, "rows": rows}


@lru_cache(maxsize=12)
def _bounds_from_bytes(raw, key, size):
    info = json.loads(raw)
    data = info.get("data")
    if info.get("check") == digest([key, data]) and len(data["rows"]) == size:
        return data["uniform"], tuple(tuple(r) for r in data["rows"])
    return None


def metadata(ids):
    from quantminer.versions import lock

    key = digest([ALGORITHM, ids])
    path = DIR / (key + ".json")

    def valid():
        try:
            cached = _bounds_from_bytes(path.read_bytes(), key, len(ids))
            if cached is not None:
                return {"uniform": cached[0], "rows": cached[1]}
        except (FileNotFoundError, RecursionError, ValueError, KeyError, TypeError, AttributeError):
            return None
        return None

    hit = valid()
    if hit is not None:
        return hit
    with lock(DIR / (key[0] + ".lock")):
        hit = valid()
        if hit is not None:
            return hit
        info = describe(ids)
        atomic(path, {"data": info, "check": digest([key, info])})
        return info


def specialize(name, sql, window=None, stats=None, *, optimize=True):
    """Transform only the exact single-list CNEquity view shape we recognize."""
    if name not in ELIGIBLE:
        return sql
    prefix = f"CREATE VIEW {name} AS "
    if not sql.startswith(prefix):
        raise ValueError("视图不符合访问约定")
    ids = REF.findall(sql)
    scanned = ids
    mode = "full"
    if optimize and os.getenv("QM_PRUNE") != "off" and ids and sql.count("read_parquet(") == 1:
        start = sql.find("read_parquet(list_value(")
        a = start + len("read_parquet(list_value(")
        b = sql.find(")", a)
        token = ", ".join("'qm:" + key + "'" for key in ids)
        if start >= 0 and sql[a:b] == token and sql.count("(union_by_name = true)") == 1:
            try:
                index = metadata(ids)
                if index["uniform"]:
                    if window:
                        scanned = [
                            key
                            for key, r in zip(ids, index["rows"], strict=True)
                            if window.accepts(r)
                        ]
                        if (
                            window.symbols
                            and name in minute_index.TABLES
                            and len(scanned) > 1
                            and sql.startswith(
                                prefix + "SELECT * FROM (SELECT CAST(symbol AS VARCHAR) AS symbol, "
                            )
                            and sql[b:]
                            == "), (union_by_name = true), (hive_partitioning = false)));"
                        ):
                            scanned = minute_index.restrict(DIR, scanned, window.symbols)
                        # Always supply a compatible schema, even for an empty result.
                        scanned = scanned or ids[:1]
                    kept = ", ".join("'qm:" + key + "'" for key in scanned)
                    sql = (sql[:a] + kept + sql[b:]).replace(
                        "(union_by_name = true)", "(union_by_name = false)"
                    )
                    mode = "uniform"
                else:
                    mode = "schema-evolution"
            except (OSError, ValueError, TypeError, KeyError):
                mode = "fallback"
                scanned = ids
    if stats is not None:
        stats[name] = {"total": len(ids), "files": len(scanned), "layout": mode}
    if window:
        text = sql[len(prefix) :].rstrip().removesuffix(";")
        return prefix + "SELECT * FROM (" + text + ") AS windowed WHERE " + window.where() + ";"
    return sql
