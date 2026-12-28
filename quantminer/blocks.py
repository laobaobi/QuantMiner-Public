"""Content-addressed price windows for the optional incremental Python reader.

Recreate the view *before* splitting months. This matters on corporate actions:
qfq prices of earlier months may change when the query end moves. The client
reuses files by the bytes of the actual result, never by a vendor timestamp.
"""

import re
from hashlib import sha256
from io import BytesIO
from zipfile import ZIP_STORED, ZipFile

from fastapi import HTTPException

from quantminer.series import SeriesQuery, query

CONTRACT = "prices-month-parquet-1"
MAX_BYTES = 24 * 1024**2


def materialize(q: SeriesQuery):
    if q.dataset != "prices" or q.cursor or q.last is not None:
        raise ValueError("月度增量只支持完整区间的证券行情查询")
    page = query(q, all_rows=True)
    frame = page.frame
    months = frame["trade_date"].dt.strftime("%Y-%m")
    pieces = frame.with_columns(months.alias("__period")).partition_by(
        "__period", maintain_order=True, include_key=False
    )
    if not pieces:
        pieces = [frame]
    parts = []
    files = []
    size = 0
    for f in pieces:
        period = f["trade_date"][0].strftime("%Y-%m") if f.height else "empty"
        buf = BytesIO()
        f.rechunk().write_parquet(buf, compression="zstd", row_group_size=65536)
        body = buf.getvalue()
        size += len(body)
        if size > MAX_BYTES:
            raise HTTPException(413, "单次月度增量结果大于 24 MiB，请减少标的或缩短区间")
        files.append(body)
        parts.append(
            {
                "period": period,
                "rows": f.height,
                "bytes": len(body),
                "sha256": sha256(body).hexdigest(),
            }
        )
    return {**page.info, "contract": CONTRACT, "parts": parts, "bytes": size}, files


def package(meta, files, indices):
    if not re.fullmatch(r"[0-9]{1,3}(,[0-9]{1,3}){0,191}", indices):
        raise ValueError("增量分区清单无效")
    parts = [int(k) for k in indices.split(",")]
    if max(parts) >= len(files) or len(set(parts)) != len(parts):
        raise ValueError("未知或重复的分区序号")
    buf = BytesIO()
    with ZipFile(buf, "w", compression=ZIP_STORED) as z:
        for i in parts:
            z.writestr(meta["parts"][i]["sha256"] + ".parquet", files[i])
    return buf.getvalue()
