"""Verified JSON responses for immutable market data and per-attempt private results."""

import gzip
import re

from fastapi import HTTPException, Request, Response

from quantminer import artifacts, monitor, versions
from quantminer.chart_pages import ChartPages, file_signature
from quantminer.runtime import dump, read
from quantminer.series_http import require_reader

overviews = ChartPages(ttl=90, entries=4, limit=12 * 1024**2, max_item=6 * 1024**2)


def use_gzip(request: Request) -> bool:
    """Choose between gzip and identity. Explicit exclusions take priority over '*'."""
    require_reader(request)
    weights = {}
    for item in ",".join(request.headers.getlist("accept-encoding")).lower().split(","):
        name, _, options = item.strip().partition(";")
        name = name.strip()
        if name not in ("gzip", "identity", "*"):
            continue
        if not options:
            weights[name] = 1.0
        else:
            q = re.fullmatch(r"\s*q\s*=\s*(0(?:\.\d{0,3})?|1(?:\.0{0,3})?)\s*", options)
            weights[name] = float(q[1]) if q else 0.0
    zipped = weights.get("gzip", weights.get("*", 0.0))
    if zipped and zipped >= weights.get("identity", 0.0):
        return True
    if weights.get("identity", weights.get("*", 1.0)) == 0:
        raise HTTPException(406, "请求未接受可用的响应编码")
    return False


def response(body: bytes, zipped: bool, version: str | None = None):
    # Mark identity explicitly so the outer gzip middleware also respects gzip;q=0.
    headers = {"Vary": "Accept-Encoding", "Content-Encoding": "gzip" if zipped else "identity"}
    if version:
        headers["X-QuantMiner-Version"] = version
    return Response(body, media_type="application/json", headers=headers)


def overview(request: Request):
    zipped = use_gzip(request)
    current = read(versions.CURRENT)
    version = current.get("version") if isinstance(current, dict) else None
    if not isinstance(version, str) or not versions.VERSION.fullmatch(version):
        raise ValueError("没有有效的已发布研究版本")
    doc = file_signature(versions.DOCS / f"{version}.json")
    table = file_signature(monitor.market_path(version))
    signature = version, doc, table

    def raw():
        return dump(monitor.market_index(version)).encode()

    def content():
        return overviews.get((signature, False), raw, retain=bool(doc and table))

    if zipped:
        body = overviews.get(
            (signature, True),
            lambda: gzip.compress(content(), compresslevel=4, mtime=0),
            retain=bool(doc and table),
        )
    else:
        body = content()
    return response(body, zipped, version)


def report(request: Request, ident: str):
    # Do not put research output, attempt status or session details into a shared cache.
    zipped = use_gzip(request)
    data = artifacts.result_bytes(ident)
    return response(data if zipped else gzip.decompress(data), zipped)
