"""Read-only research exports under the workbench's existing private session."""

import threading
from contextlib import ExitStack, contextmanager
from io import BytesIO
from time import monotonic
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request, Response

from quantminer import blocks
from quantminer.chart_pages import chart_key, pages
from quantminer.runtime import dump
from quantminer.series import FREQUENCIES, TABLES, SeriesQuery, query
from quantminer.versions import ARCHIVED, manifest

router = APIRouter(prefix="/api/series")
slots = threading.BoundedSemaphore(3)
bulk = threading.BoundedSemaphore(2)
MAX_OUTPUT = 24 * 1024**2


def require_reader(request: Request) -> None:
    if getattr(request.state, "role", None) not in ("owner", "reader"):
        raise HTTPException(401, "请先登录私有工作台")


@router.get("/catalog")
def catalog(request: Request):
    require_reader(request)
    pub = manifest()
    return {
        "contract": "series-2",
        "version": pub["version"],
        "day": pub["content"]["as_of"],
        "intervals": FREQUENCIES,
        "prices": ["raw", "hfq", "qfq"],
        "max_page": 10000,
        "datasets": {
            key: {
                "date": item.day,
                "primary": item.primary.split(),
                "selector": item.key,
                "fields": item.selected.split() + ["observed_date", "source"],
                "default": "reconstructed" if item.daily else "observed",
            }
            for key, item in TABLES.items()
            if key in pub["content"]["sql"] and key not in ARCHIVED
        },
    }


def parse(request, q):
    require_reader(request)
    if len(q.encode()) > 5500:
        raise HTTPException(413, "查询说明太长，请缩小字段或证券范围")
    return SeriesQuery.model_validate_json(q)


@contextmanager
def slot(timeout=0.8, *, chart=False):
    """Reserve headroom for interactive charts even during two bulk reads."""
    deadline = monotonic() + timeout
    with ExitStack() as exits:
        for gate in (slots,) if chart else (bulk, slots):
            if not gate.acquire(timeout=max(0.0, deadline - monotonic())):
                raise HTTPException(
                    429, "正在处理其他读取，请稍后重试", headers={"Retry-After": "2"}
                )
            exits.callback(gate.release)
        yield


@router.get("/blocks")
def incremental(request: Request, q: str, parts: str | None = None):
    spec = parse(request, q)
    with slot():
        if parts and not spec.version:
            raise ValueError("下载时请固定规划版本")
        meta, files = blocks.materialize(spec)
        if parts is None:
            return meta
        data = blocks.package(meta, files, parts)
        return Response(
            data,
            media_type="application/zip",
            headers={"X-QuantMiner-Version": meta["version"], "X-QuantMiner-Query": meta["query"]},
        )


def encoded_page(spec, fmt, timeout, *, chart=False):
    bars_per_day = 240 if spec.interval == "1m" else 48 if spec.interval.endswith("m") else 1
    small = chart and ((spec.end - spec.start).days + 1) * bars_per_day <= 50_000
    with slot(timeout, chart=small):
        result = query(spec)
        meta = dump(result.info)
        frame = result.frame
        if fmt == "json":
            data = ('{"meta":' + meta + ',"data":' + frame.write_json() + "}").encode()
        else:
            chunk = BytesIO()
            if fmt == "arrow":
                frame.write_ipc(chunk)
            else:
                frame.write_parquet(chunk, compression="zstd")
            data = chunk.getvalue()
        if len(data) > MAX_OUTPUT:
            raise HTTPException(413, "批次文件较大，请降低 page_size")
        return data, result.info["version"], meta, result.info["offset"]


@router.get("")
def export_page(request: Request, q: str, fmt: Literal["json", "arrow", "parquet"] = "json"):
    spec = parse(request, q)
    key = chart_key(spec, fmt)
    if key is None:
        data, version, meta, offset = encoded_page(spec, fmt, 0.8)
    else:
        data = pages.get(key, lambda: encoded_page(spec, fmt, 3, chart=True)[0])
        version = spec.version
    media = "application/json"
    headers = {"X-QuantMiner-Version": version}
    if fmt != "json":
        media = (
            "application/vnd.apache.arrow.file"
            if fmt == "arrow"
            else "application/vnd.apache.parquet"
        )
        headers["X-QuantMiner-Meta"] = quote(meta, safe="")
        headers["Content-Disposition"] = f'attachment; filename="quantminer-{offset}.{fmt}"'
    return Response(data, media_type=media, headers=headers)
