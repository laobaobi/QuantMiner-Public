"""Shared settings. Importing the SDK must not open the lake or a database."""

import hashlib
import json
import os
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
SH = ZoneInfo("Asia/Shanghai")
# The public edition uses a separate, opt-in sandbox.
STATE = Path(os.environ.get("QM_PUBLIC_ROOT", ROOT / ".sandbox")).expanduser().resolve()
HOME = STATE / "research"
AIR = STATE / "airflow"
LAKE = STATE / "lake"
DSN = os.environ.get("QM_PUBLIC_DSN", "dbname=quantminer_demo connect_timeout=3")
SCHEMA = "qm_demo"
if not re.fullmatch("qm_demo(?:_[a-z0-9]+)?", SCHEMA):
    raise ValueError("Restricted to QuantMiner schema")


def now():
    return datetime.now(UTC).isoformat()


def dump(data):
    return json.dumps(
        data,
        default=str,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def digest(data):
    return hashlib.sha256(dump(data).encode()).hexdigest()


def sha(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def atomic(path, data):
    """Only publish complete files, including when two workers finish together."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        name = Path(f.name)
        try:
            f.write(data if isinstance(data, bytes) else dump(data).encode())
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            name.unlink(missing_ok=True)
            raise
    name.replace(path)


def read(path, default=None):
    try:
        return json.loads(Path(path).read_bytes())
    except FileNotFoundError:
        return default


def require_data():
    if HOME.is_relative_to("/data") and not Path("/data").is_mount():
        raise RuntimeError("数据盘未挂载，禁止写入系统盘")
    HOME.mkdir(exist_ok=True, parents=True, mode=0o700)


def sql_rows(db, query, params=None):
    cur = db.execute(query, params or [])
    names = [d[0] for d in cur.description]
    return [dict(zip(names, row, strict=True)) for row in cur.fetchall()]
