"""Exact, optional symbol membership for frozen minute Parquet files.

The map stores a single bit per distinct symbol and file, never any prices.
Only a fully read column of a verified immutable object may exclude its file.
An unknown file or a changed file always goes through normal view validation.
"""

from __future__ import annotations

import hashlib
import json
import re
import stat
import zlib
from functools import lru_cache
from types import MappingProxyType

from quantminer.runtime import atomic, dump, sha

TABLES = ("minute_bars", "minute_bars_5m")
NAME = "minute-symbols-v1.z"
MAX_BYTES = 8 * 1024**2
MAX_JSON = 48 * 1024**2
MAX_CODES = 65_536
CODE = re.compile(r"[0-9]{6}\.[A-Z]{2}")
EMPTY = MappingProxyType({})


def signature(path):
    item = path.lstat()
    if not stat.S_ISREG(item.st_mode):
        raise ValueError("分钟分区并非常规文件")
    return item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns, item.st_ctime_ns


def members(path, key):
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.parquet as pq

    before = signature(path)
    if sha(path) != key:
        raise ValueError("分钟分区摘要不符")
    with pq.ParquetFile(path) as parquet:
        schema = parquet.schema_arrow
        idx = schema.get_field_index("symbol")
        if idx < 0 or schema.field(idx).type not in (pa.string(), pa.large_string()):
            raise ValueError("证券列类型不支持索引")
        symbols = set()
        seen = 0
        for part in parquet.iter_batches(columns=["symbol"], use_threads=False):
            seen += part.num_rows
            symbols.update(pc.unique(part.column(0)).to_pylist())
            if len(symbols) > MAX_CODES:
                raise ValueError("分钟分区超出证券索引限制")
        symbols.discard(None)  # NULL cannot satisfy symbol IN (...)
        if (
            seen != parquet.metadata.num_rows
            or any(not CODE.fullmatch(c) for c in symbols)
            or signature(path) != before
        ):
            raise ValueError("分钟分区未完整读取")
    return before, symbols


@lru_cache(maxsize=2)
def decode(raw):
    body = raw[32:]
    if not body or raw[:32] != hashlib.sha256(body).digest():
        raise ValueError("分钟索引校验失败")
    stream = zlib.decompressobj()
    payload = stream.decompress(body, MAX_JSON)
    if not stream.eof or stream.unused_data:
        raise ValueError("分钟索引长度无效")
    fmt, names, rows = json.loads(payload)
    if fmt != NAME or not isinstance(names, list) or len(names) > MAX_CODES:
        raise ValueError("分钟索引版本或长度无效")
    codes = {code: i for i, code in enumerate(names) if CODE.fullmatch(code)}
    if len(names) != len(codes) or not isinstance(rows, dict):
        raise ValueError("分钟索引的证券字典无效")
    entries = {}
    for key, (sig, value) in rows.items():
        if len(sig) != 5 or not re.fullmatch("[0-9a-f]{64}", key):
            raise ValueError("分钟索引记录无效")
        bits = int(value, 16)
        if bits < 0 or bits.bit_length() > len(codes):
            raise ValueError("分钟索引越界")
        entries[key] = (tuple(sig), bits)
    return MappingProxyType(codes), MappingProxyType(entries)


def load(directory):
    try:
        with (directory / NAME).open("rb") as stream:
            data = stream.read(MAX_BYTES + 1)
        if len(data) <= MAX_BYTES:
            return decode(data)
    except (OSError, TypeError, ValueError, AttributeError, RecursionError, zlib.error):
        pass
    return EMPTY, EMPTY


def restrict(directory, candidates, symbols):
    """Filter only files whose complete column proves none of the codes occur."""
    from quantminer.versions import object_path

    codes, rows = load(directory)
    if not rows or not symbols:
        return candidates
    selection = 0
    for code in symbols:
        if code in codes:
            selection |= 1 << codes[code]
    kept = []
    for key in candidates:
        row = rows.get(key)
        if row and not (row[1] & selection):
            try:
                if signature(object_path(key)) == row[0]:
                    continue
            except (OSError, ValueError):
                pass
        kept.append(key)
    return kept


def prepare(content):
    """Build once, then reuse unchanged objects, even after a new release."""
    from quantminer.partitions import DIR, REF
    from quantminer.versions import lock, object_path

    ids = sorted({k for table in TABLES for k in REF.findall(content["sql"].get(table, ""))})
    if not ids:
        return {"files": 0, "built": 0, "skipped": 0}
    with lock(DIR / "minute-index.lock"):
        old_codes, old = load(DIR)
        codes = dict(old_codes)
        rows = {}
        built = 0
        for key in ids:
            try:
                path = object_path(key)
                prior = old.get(key)
                if prior and prior[0] == signature(path):
                    sig, bits = prior
                else:
                    sig, names = members(path, key)
                    if sig[2] != content["sizes"][key]:
                        continue
                    bits = 0
                    for symbol in sorted(names):
                        bit = codes.setdefault(symbol, len(codes))
                        if bit >= MAX_CODES:
                            raise ValueError("证券字典容量不足")
                        bits |= 1 << bit
                    built += 1
                rows[key] = (sig, format(bits, "x"))
            except (OSError, TypeError, ValueError, KeyError):
                continue
        result = {"files": len(ids), "built": built, "skipped": len(ids) - len(rows)}
        if built or len(rows) != len(old):
            payload = dump([NAME, list(codes), rows]).encode()
            if len(payload) > MAX_JSON or len(codes) > MAX_CODES:
                raise ValueError("证券索引超出容量限制")
            body = zlib.compress(payload, 3)
            raw = hashlib.sha256(body).digest() + body
            if len(raw) > MAX_BYTES or len(decode(raw)[1]) != len(rows):
                raise ValueError("分钟索引未通过写前校验")
            atomic(DIR / NAME, raw)
        return result


def optional(content):
    """An index failure must not prevent publishing a validated price history."""
    try:
        summary = prepare(content)
    except (OSError, TypeError, ValueError, KeyError, RuntimeError, ImportError, zlib.error) as exc:
        return {"state": "fallback", "reason": type(exc).__name__}
    return {**summary, "state": "partial" if summary["skipped"] else "ready"}


if __name__ == "__main__":
    from quantminer.versions import manifest

    print(prepare(manifest()["content"]))
