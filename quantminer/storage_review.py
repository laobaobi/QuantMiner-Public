"""Read-only archive and storage evidence. No implied permission to delete objects."""

from collections import defaultdict

import psutil

from quantminer import materialize, store, versions
from quantminer.runtime import HOME, ROOT, now, read


def references():
    refs = defaultdict(dict)
    with store.db() as c:
        for row in c.execute("""select summary->>'version' as v, count(*) as total,
               count(*) filter(where archived) as kept
            from jobs where state='succeeded' and summary ? 'version'
            group by summary->>'version'""").fetchall():
            refs[row["v"]].update(total=row["total"], kept=row["kept"])
        for row in c.execute(
            """select version as v,count(*) as settled from statements group by version"""
        ).fetchall():
            refs[row["v"]].update(settled=row["settled"])
    return refs


def inventory(current, refs):
    active = current["version"]
    sizes = dict(current["content"]["sizes"])
    recent = sorted(
        [
            p
            for p in versions.DOCS.glob("*.json")
            if versions.VERSION.fullmatch(p.stem) and p.stem != active and not p.is_symlink()
        ],
        key=lambda p: p.stat().st_mtime_ns,
        reverse=True,
    )
    # Keep the private dashboard responsive for long-lived accounts. The
    # lower bound is explicit; it never drives garbage collection.
    top = recent[:29]
    known = [active] + [p.stem for p in top]
    rows = []
    for v in known:
        item = current if v == active else versions.manifest(v)
        files = item["content"]["sizes"]
        overlaps = sum(size for key, size in files.items() if key in current["content"]["sizes"])
        if any(k in sizes and sizes[k] != n for k, n in files.items()):
            raise ValueError("相同对象的大小记录不一致")
        sizes.update(files)
        rows.append(
            {
                "version": v,
                "day": item["content"]["as_of"],
                "active": v == active,
                "created": item["created"],
                "objects": len(files),
                "bytes": sum(files.values()),
                "overlap": overlaps,
                "total": 0,
                "kept": 0,
                "settled": 0,
                **refs.get(v, {}),
            }
        )
    return {
        "versions": rows,
        "count": 1 + len(recent),
        "unique": sum(sizes.values()),
        "saved": sum(d["bytes"] for d in rows) - sum(sizes.values()),
        "capped": len(recent) > 29,
    }


def last_drill():
    raw = read(ROOT / ".tools" / "restore-drill.json", {})
    metrics = read(ROOT / ".tools" / "rc31" / "recovery-timing.json", {})
    if not raw:
        return None
    fields = ("archive_bytes", "files", "unpack_seconds", "total_seconds", "same", "full")
    result = {k: raw.get(k) for k in fields}
    detail = raw.get("result") or {}
    result.update(
        version=detail.get("version"),
        days=detail.get("days"),
        fills=detail.get("fills"),
        sets=len(raw.get("native") or {}),
        control=len(raw.get("control") or {}),
    )
    if raw.get("when"):
        result["when"] = raw["when"]
    if (
        raw.get("full")
        and raw.get("archive_sha256")
        and raw["archive_sha256"] == metrics.get("archive_sha256")
    ):
        result["pack_seconds"] = metrics.get("pack_seconds")
        if metrics.get("when"):
            result.setdefault("when", metrics["when"])
    return result


def summary():
    current = versions.manifest()
    cold = {"version": current["version"], "state": "unconfirmed", "enabled": False}
    data = inventory(current, references())
    disk = psutil.disk_usage(str(HOME))
    sys = psutil.disk_usage(str(ROOT))
    return {
        **data,
        "cold": cold,
        "cache": materialize.stats(),
        "reserve": materialize.RESERVE,
        "disk": disk._asdict(),
        "system": sys._asdict(),
        "checked": now(),
        "drill": last_drill(),
    }
