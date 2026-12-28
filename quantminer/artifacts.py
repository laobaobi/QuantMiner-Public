"""Immutable run outputs, reproducibility metadata and opt-in archive retention."""

import json
import gzip
import hashlib
import io
import zipfile
from datetime import datetime, UTC
from quantminer import store
from quantminer.runtime import atomic, dump, digest, read, sha, ROOT


def sources():
    return sorted(
        [
            p
            for folder in ("quantminer", "research")
            for p in (ROOT / folder).rglob("*")
            if not p.is_symlink()
            if p.suffix in (".py", ".sql") and "__pycache__" not in p.parts
        ]
        + [ROOT / "requirements.txt"]
    )


def snapshot_code():
    return {str(p.relative_to(ROOT)): sha(p) for p in sources()}


def bundle(job, hashes):
    file = store.output(job) / "code.zip"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for path, name_hash in hashes.items():
            data = (ROOT / path).read_bytes()
            if hashlib.sha256(data).hexdigest() != name_hash:
                raise ValueError("代码版本在任务执行中变化，请重试")
            z.writestr(path, data)
    atomic(file, buf.getvalue())
    return file


def write(job, report, hashes, original_zip=None):
    out = store.output(job)
    if original_zip:
        zip_path = out / "code.zip"
        atomic(zip_path, original_zip.read_bytes())
    else:
        zip_path = bundle(job, hashes)
    binary = gzip.compress(dump(report).encode(), compresslevel=4, mtime=0)
    atomic(out / "result.json.gz", binary)
    meta = {
        "run": job["id"],
        "attempt": job["attempt"],
        "code": digest(hashes),
        "code_zip": sha(zip_path),
        "data": report.get("version"),
        "kind": job["kind"],
        "output": sha(out / "result.json.gz"),
        "fingerprint": report.get("fingerprint"),
        "created": datetime.now(UTC).isoformat(),
    }
    atomic(out / "manifest.json", meta)
    return meta


def result_bytes(ident):
    """Verify the exact bytes served. An expired or different attempt is never reused."""
    row = store.lookup(ident)
    if row["state"] != "succeeded":
        raise ValueError("结果未生成或已经到期")
    out = store.output(row)
    meta = read(out / "manifest.json")
    if (
        not isinstance(meta, dict)
        or meta.get("run") != row["id"]
        or meta.get("attempt") != row["attempt"]
    ):
        raise ValueError("缺少结果文件或任务批次不匹配")
    try:
        data = (out / "result.json.gz").read_bytes()
    except FileNotFoundError as exc:
        raise ValueError("缺少结果文件或校验不通过") from exc
    if (
        not data.startswith(b"\x1f\x8b\x08")
        or meta.get("output") != hashlib.sha256(data).hexdigest()
    ):
        raise ValueError("缺少结果文件或校验不通过")
    return data


def read_result(ident):
    with gzip.open(io.BytesIO(result_bytes(ident)), "rt", encoding="utf8") as f:
        return json.load(f)


def pin(ident):
    from quantminer.lineage import retain

    return retain(ident)


def expire():
    """Only files created in our own per-attempt directory. No data lake deletion."""
    from quantminer.lineage import held

    with store.db() as c:
        rows = c.execute("""select * from jobs where not archived and expires<now()
            and state in ('succeeded','failed','cancelled') for update skip locked limit 100""").fetchall()
        for job in rows:
            if held(c, job["id"]):
                continue
            out = store.output(job)
            if not out.resolve().is_relative_to(store.OUTPUT.resolve()):
                raise RuntimeError("实验目录越界")
            for n in range(1, job["attempt"] + 1):
                attempt = out.parent / str(n)
                if attempt.is_symlink() or out.parent.is_symlink():
                    raise RuntimeError("异常结果目录")
                for name in (
                    "code.zip",
                    "manifest.json",
                    "result.json.gz",
                    "snapshot.json",
                    "failure.log",
                ):
                    (attempt / name).unlink(missing_ok=True)
            c.execute(
                """update jobs set state='expired',summary=null,payload='{}', stage='暂存到期',
                     error=null where id=%s""",
                (job["id"],),
            )
            store.log(c, job["id"], "未归档结果已过期")


def public_preview(ident):
    job = store.lookup(ident)
    if job["kind"] not in ("backtest", "portfolio") or job["state"] != "succeeded":
        raise ValueError("只支持已完成的收益报告")
    from quantminer.public_report import from_result

    return from_result(read_result(ident))
