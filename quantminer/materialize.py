"""Derived factor series. Immutable input columns and algorithms jointly identify a cache entry."""

import os
import time
import shutil
import tempfile
from functools import lru_cache
from pathlib import Path
import polars as pl
from quantminer.runtime import HOME, ROOT, digest, atomic, sha, read
from quantminer.versions import lock

CACHE = HOME / "factor-cache"
QUOTA = 2 * 1024**3
RESERVE = 27 * 1024**3


@lru_cache(maxsize=1)
def source_version():
    paths = [
        ROOT / "quantminer" / (k + ".py")
        for k in (
            "factors",
            "materialize",
            "panel",
            "features",
            "stock_identity",
            "fund_terms",
            "fund_returns",
        )
    ]
    paths += sorted(f for f in (ROOT / "research").rglob("*.py") if not f.is_symlink())
    return digest([pl.__version__, [(str(p.relative_to(ROOT)), sha(p)) for p in paths]])


def scope(doc, first, last, symbols, fields, *, gross_funds=False):
    """News updates alone cannot change a price factor. Daily/adjustment changes always can."""
    inputs = {
        "instruments",
        "trading_status",
        "daily_bars_including_otc",
        "daily_bars",
        "adj_factors_including_otc",
        "adj_factors",
    }
    from quantminer.features import dependencies

    inputs.update(dependencies(fields))
    if gross_funds:
        inputs.add("corporate_actions")
    return digest(
        [
            source_version(),
            first,
            last,
            sorted(set(symbols)),
            {k: doc["content"]["sql"][k] for k in sorted(inputs)},
        ]
    )


def stats():
    return {**read(CACHE / "stats.json", {}), "limit": QUOTA, "mode": "temporary"}


def collect():
    """Hold the maintenance lock while accounting for completed files only."""
    items = []
    for item in CACHE.glob("*.parquet"):
        try:
            st = item.stat()
            items.append((st.st_mtime, st.st_size, item))
        except FileNotFoundError:
            continue
    used = sum(n for _, n, _ in items)
    n_items = len(items)
    cutoff = time.time() - 7 * 86400
    for stamp, size, item in sorted(items):
        if stamp >= cutoff and used <= QUOTA:
            break
        item.unlink(missing_ok=True)
        item.with_suffix(".json").unlink(missing_ok=True)
        used -= size
        n_items -= 1
    return used, n_items


def derive(frame, exprs, base, *, directory=None):
    """Allow same-window factors to be reused across weights, costs, strategies and jobs."""
    if not base or os.getenv("QM_CACHE") == "off":
        return frame.with_columns(**exprs)
    root = directory or CACHE
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    # At most 64 lock files. Only identical inputs (or hash collisions) wait for a producer.
    with lock(root / ("part-" + str(int(base[:4], 16) % 64) + ".lock")):
        hits = {}
        todo = {}
        paths = {}
        for name, expr in exprs.items():
            p = root / (digest([base, name, frame.height]) + ".parquet")
            paths[name] = p
            try:
                info = read(p.with_suffix(".json"), {})
                if info.get("scope") == base and info.get("sha256") == sha(p):
                    col = pl.read_parquet(p, columns=[name])[name]
                    if len(col) == frame.height and col.dtype == pl.Float64:
                        os.utime(p, None)
                        hits[name] = col
                        continue
            except (OSError, ValueError, pl.exceptions.PolarsError):
                pass
            todo[name] = expr
        data = frame.with_columns(**todo)
        if hits:
            data = data.with_columns(**hits)
        for name in todo:
            p = paths[name]
            if (
                data[name].estimated_size() > QUOTA // 2
                or shutil.disk_usage(root).free < RESERVE + data[name].estimated_size()
            ):
                continue
            try:
                with tempfile.NamedTemporaryFile(dir=root, suffix=".tmp", delete=False) as f:
                    temp = Path(f.name)
                    data.select(name).write_parquet(f, compression="zstd", compression_level=2)
                checksum = sha(temp)
                with lock(root / "usage.lock"):
                    temp.replace(p)
                    atomic(
                        p.with_suffix(".json"),
                        {"scope": base, "name": name, "rows": frame.height, "sha256": checksum},
                    )
            except OSError:
                # The derived cache is never required for reproducibility.
                continue
            finally:
                if "temp" in locals():
                    temp.unlink(missing_ok=True)
        if directory is None:
            with lock(root / "usage.lock"):
                used, items = collect()
                prev = stats()
                atomic(
                    root / "stats.json",
                    {
                        "hits": prev.get("hits", 0) + len(hits),
                        "misses": prev.get("misses", 0) + len(todo),
                        "bytes": used,
                        "items": items,
                    },
                )
        return data.select(frame.columns + list(exprs))
