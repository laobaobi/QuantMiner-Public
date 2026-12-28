"""Isolate research readers from live publications. No writes to the CNEquity catalog."""

from contextlib import contextmanager
from copy import deepcopy
from functools import lru_cache
import json
import stat
import threading
from pathlib import Path
import re
import fcntl
import os
import shutil
import tempfile
import argparse

import duckdb

from quantminer.runtime import HOME, LAKE, atomic, digest, read, now, sha, require_data
from quantminer.inventory import DATES
from quantminer.integrity import verify_files
from quantminer.quality import SQL

ROOT = HOME / "versions"
OBJECTS = ROOT / "objects"
DOCS = ROOT / "manifests"
CURRENT = ROOT / "current.json"
FILES = re.compile(r"'(" + re.escape(LAKE.as_posix()) + r"/[^']+\.parquet)'")
# Ordered, whitelisted view dependencies. No SELECT or pathname from the web.
BASE = (
    "instruments",
    "trading_calendar",
    "trading_status",
    "daily_bars_including_otc",
    "daily_bars",
    "adj_factors_including_otc",
    "adj_factors",
    "daily_bars_adj",
    "index_bars",
    "corporate_actions",
    "etf_profiles",
)
VIEWS = tuple(
    dict.fromkeys(
        (
            *BASE,
            "news_headlines",
            "flash_news_wire_legacy",
            *DATES,
            "minute_bars",
            "minute_bars_5m",
            "market_breadth",
        )
    )
)
# Historical versions remain readable without recapturing dormant tables.
ARCHIVED = ("top_holders",)
VERSION = re.compile(r"[0-9a-f]{64}")


@lru_cache(maxsize=4)
def _validated(version, raw):
    """Only equal bytes can share a digest check. Callers never get this object."""
    data = json.loads(raw)
    if (
        not isinstance(data, dict)
        or data.get("version") != version
        or not isinstance(data.get("content"), dict)
        or digest(data["content"]) != version
    ):
        raise ValueError("研究版本不存在或清单损坏，禁止回退")
    return data


def manifest(version=None):
    if not version:
        version = (read(CURRENT) or {}).get("version")
    if not VERSION.fullmatch(version or ""):
        raise ValueError("没有有效的已发布研究版本")
    try:
        raw = (DOCS / f"{version}.json").read_bytes()
    except FileNotFoundError as exc:
        raise ValueError("研究版本不存在或清单损坏，禁止回退") from exc
    if len(raw) > 4 * 1024**2:
        return _validated.__wrapped__(version, raw)
    return deepcopy(_validated(version, raw))


def object_path(key):
    if not VERSION.fullmatch(key):
        raise ValueError("Bad object reference")
    return OBJECTS / key[:2] / (key + ".parquet")


def preserve(src, cache):
    """Copy once per content digest. Native cleanup may unlink the source."""
    real = src.resolve(strict=True)
    if not real.is_relative_to((LAKE / "lake" / "data").resolve()) or src.is_symlink():
        raise ValueError("Unexpected source partition")
    stat = real.stat()
    sig = [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]
    old = cache.get(str(real))
    if old and old["stat"] == sig and object_path(old["key"]).is_file():
        return old["key"]
    key = sha(real)
    target = object_path(key)
    if not target.is_file():
        if shutil.disk_usage(ROOT).free < 27 * 1024**3 + stat.st_size:
            raise RuntimeError("剩余空间低于研究快照安全线")
        target.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as buf:
            temp = Path(buf.name)
            with real.open("rb") as f:
                shutil.copyfileobj(f, buf, 2**20)
            buf.flush()
            os.fsync(buf.fileno())
        if sha(temp) != key:
            temp.unlink()
            raise ValueError("Partition changed during copy")
        temp.chmod(0o400)
        temp.replace(target)
    if target.stat().st_size != stat.st_size:
        raise ValueError("Research object corrupted")
    cache[str(real)] = {"key": key, "stat": sig}
    return key


@contextmanager
def lock(path, shared=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        fcntl.flock(f, fcntl.LOCK_SH if shared else fcntl.LOCK_EX)
        yield


# Only short chart queries use this host. A dedicated session per request
# keeps temp views local. No mutable connection is handed to two readers.
_chart_guard = threading.Lock()


@lru_cache(maxsize=1)
def _chart_host(pid, threads, memory):
    host = duckdb.connect(config={"threads": threads, "memory_limit": memory})
    host.execute("set preserve_insertion_order=false")
    return host


@contextmanager
def _session(shared):
    threads = int(os.getenv("QM_THREADS", "4"))
    memory = os.getenv("QM_DB_MEM", "5GB")
    if shared:
        with _chart_guard:
            host = _chart_host(os.getpid(), threads, memory)
            db = host.cursor()
    else:
        db = duckdb.connect(config={"threads": threads, "memory_limit": memory})
    try:
        db.execute("set timezone='Asia/Shanghai'")
        if not shared:
            db.execute("set preserve_insertion_order=false")
        yield db
    finally:
        db.close()


def _views(content, tables):
    needed = set(tables) if tables is not None else set(content["sql"])
    if "flash_news_wire" in needed:
        needed.update(["news_headlines", "flash_news_wire_legacy"])
    if "daily_bars_adj" in needed:
        needed.update(["daily_bars", "adj_factors"])
    for base in ("daily_bars", "adj_factors"):
        if base in needed:
            needed.update(["instruments", base + "_including_otc"])
    missing = needed - content["sql"].keys()
    if missing:
        raise ValueError("未发布的数据集 " + ",".join(sorted(missing)))
    return needed


def _references(content, needed):
    refs = {
        key for table in needed for key in re.findall(r"'qm:([a-f0-9]{64})'", content["sql"][table])
    }
    if refs - content["sizes"].keys():
        raise ValueError("研究分区未登记在版本清单中")
    return refs


def same_inputs(version, anchor, tables):
    """Restrict a dated review to identical input views and referenced objects."""
    if not tables or not all(
        isinstance(v, str) and VERSION.fullmatch(v) for v in (version, anchor)
    ):
        return False
    try:
        a = manifest(version)["content"]
        b = manifest(anchor)["content"]
        if a["schema"] != b["schema"] or a["as_of"] != b["as_of"]:
            return False
        needed = _views(a, tables)
        if needed != _views(b, tables) or any(a["sql"][k] != b["sql"][k] for k in needed):
            return False
        refs = _references(a, needed)
        return (
            bool(refs)
            and refs == _references(b, needed)
            and all(a["sizes"][r] == b["sizes"][r] for r in refs)
        )
    except (ValueError, KeyError, OSError, TypeError):
        return False


@contextmanager
def reader(version=None, tables=None, verify=False, *, window=None, scan_stats=None, chart=False):
    """Use a private session for every request. General SQL never shares a host."""
    doc = manifest(version)
    content = doc["content"]
    needed = _views(content, tables)
    if verify:
        references = _references(content, needed)
        verify_files(
            content["sizes"] if tables is None else {k: content["sizes"][k] for k in references},
            object_path,
        )
    shared = bool(
        chart
        and not verify
        and window
        and len(window.symbols) == 1
        and needed <= set(BASE) | {"minute_bars", "minute_bars_5m"}
        and os.getenv("QM_CHART_HOST") != "off"
    )
    with _session(shared) as db:
        for table in (*VIEWS, *ARCHIVED):
            if table not in needed:
                continue
            sql = content["sql"][table]
            if not sql.startswith(f"CREATE VIEW {table} AS "):
                raise ValueError("Unknown view definition")
            from quantminer.partitions import specialize

            sql = specialize(table, sql, window, scan_stats, optimize=not verify)

            def substitute(m):
                key = m[1]
                path = object_path(key)
                try:
                    item = path.lstat()
                except FileNotFoundError as exc:
                    raise ValueError("研究分区损坏 " + key) from exc
                if not stat.S_ISREG(item.st_mode) or item.st_size != content["sizes"][key]:
                    raise ValueError("研究分区损坏 " + key)
                return "'" + str(path).replace("'", "''") + "'"

            stmt = re.sub(r"'qm:([a-f0-9]{64})'", substitute, sql)
            if LAKE.as_posix() in stmt or len(db.extract_statements(stmt)) != 1:
                raise ValueError("Unsafe snapshot reference: " + table)
            if shared:
                stmt = stmt.replace("CREATE VIEW ", "CREATE TEMPORARY VIEW ", 1)
            db.execute(stmt)
        yield db


def freeze(progress=lambda *a: None, *, expected=None):
    require_data()
    with lock(ROOT / "refresh.lock"):
        return _freeze(progress, expected)


def _freeze(progress, expected):
    from cnequity.storage.catalog_bridge import lake_read

    cache = read(ROOT / "cache.json", {})
    sqls = {}
    sizes = {}
    origin = LAKE / "duckdb/cnequity.duckdb"
    progress(4, "等待采集任务释放写入锁")
    # Acquire all writer lanes only for capturing immutable files, not for replay.
    with (
        lock(LAKE.parent / ".writer.lock"),
        lake_read(LAKE / "lake"),
        duckdb.connect(str(origin), read_only=True) as live,
    ):
        raw = dict(
            live.execute("select view_name,sql from duckdb_views() where not internal").fetchall()
        )
        for i, name in enumerate(VIEWS):
            if name not in raw:
                if name in BASE:
                    raise ValueError("基础视图缺失 " + name)
                continue

            def save(m):
                key = preserve(Path(m[1]), cache)
                sizes[key] = object_path(key).stat().st_size
                return "'qm:" + key + "'"

            statement = FILES.sub(save, raw[name])
            if LAKE.as_posix() in statement:
                raise ValueError("视图未完全冻结 " + name)
            sqls[name] = statement
            progress(5 + int(65 * (i + 1) / len(VIEWS)), name)
        day = live.execute("select max(trade_date) from daily_bars").fetchone()[0]
        if expected and str(day) != str(expected):
            raise ValueError(f"研究发布日期不符，要求 {expected}，实际 {day}")
        if not day:
            raise ValueError("行情为空")
        atomic(ROOT / "cache.json", cache)
    content = {"sql": sqls, "sizes": sizes, "as_of": str(day), "schema": 1}
    key = digest(content)
    doc = {"version": key, "created": now(), "content": content}
    path = DOCS / f"{key}.json"
    if not path.exists():
        atomic(path, doc)
    progress(75, "校验分区、交易日及量价")
    with reader(key) as db:
        if not db.execute(
            "select count(*) from trading_calendar where is_trading and trade_date=?", [day]
        ).fetchone()[0]:
            raise ValueError("交易日历缺失")
        issues = db.execute(SQL, {"day": day}).fetchall()
        blockers = [(x[0], x[2]) for x in issues if x[1] == "block"]
        if blockers:
            raise ValueError(f"当日核心检查未通过 {len(blockers)} 条 {blockers[:3]}")
        count = db.execute(
            "select count(*) from daily_bars where trade_date=? and volume>0", [day]
        ).fetchone()[0]
        if not count:
            raise ValueError("没有可用成交")
    previous = read(CURRENT) or {}
    if previous.get("as_of", "") > str(day):
        raise ValueError("拒绝以旧交易日覆盖当前版本")
    result = {
        "version": key,
        "as_of": str(day),
        "created": manifest(key)["created"],
        "partitions": len(sizes),
        "bytes": sum(sizes.values()),
        "traded": count,
        "reviews": len(issues),
    }
    from quantminer.monitor import index_warehouse, market_index

    # A reader must never see a new trading date with the previous inventory.
    index_warehouse(key, lambda x, m: progress(78 + int(0.16 * x), m))
    progress(95, "生成分池行情与行业宽度")
    market = market_index(key)
    if not market["data"] or market["as_of"] != result["as_of"]:
        raise ValueError("行情索引与版本日期不一致")
    progress(98, "库存、行情与量价检查就绪，切换研究版本")
    atomic(CURRENT, result)
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--verify", action="store_true")
    args = p.parse_args()
    if args.verify:
        with reader(verify=True) as db:
            print(db.execute("select count(*),max(trade_date) from daily_bars").fetchall())
    else:
        print(freeze(print))
