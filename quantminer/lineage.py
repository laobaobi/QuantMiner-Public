"""Preserve all source decisions for a retained portfolio or a paper account."""

from contextlib import contextmanager
from hashlib import sha256
from zipfile import ZipFile

from quantminer import store
from quantminer.integrity import verify_files
from quantminer.runtime import atomic, digest, read, sha
from quantminer.versions import manifest, object_path


@contextmanager
def decisions(ids, *, portfolio=None):
    """Close the gap between checking an input and committing the child job."""
    keys = sorted(set(ids) | ({portfolio} if portfolio else set()))
    with store.db() as db:
        rows = db.execute(
            "select id,kind,state from jobs where id=any(%s) order by id for share",
            (keys,),
        ).fetchall()
        if len(rows) != len(keys) or any(
            r["kind"] != ("portfolio" if r["id"] == portfolio else "backtest")
            or r["state"] != "succeeded"
            for r in rows
        ):
            raise ValueError("建账或组合要求所有来源回测均可读取")
        yield


def held(db, ident):
    # Failed references do not pin their parents. An active account protects its
    # own origin and, when that origin is a portfolio, the portfolio's inputs.
    return (
        db.execute(
            """
        select 1 from jobs j
        where (
            (j.kind='portfolio' and j.payload->'weights' ? %s
             and (j.state in ('queued','running')
                  or (j.state='succeeded' and
                       (j.archived or j.expires>now() or exists (
                           select 1 from accounts a where a.origin=j.id and a.state<>'stopped')))))
            or (j.state in ('queued','running') and
                (j.payload->>'_replay'=%s or
                 (j.kind='paper_open' and (j.payload->>'source'=%s
                     or j.payload->'legs'->'strategies' ? %s))))
        )
        union all select 1 from accounts where origin=%s and state<>'stopped'
        limit 1
        """,
            (ident, ident, ident, ident, ident),
        ).fetchone()
        is not None
    )


def verify(job, *, required=None):
    folder = store.output(job)
    info = read(folder / "manifest.json")
    if not info or info["run"] != job["id"] or info["attempt"] != job["attempt"]:
        raise ValueError("实验归档清单与任务不一致")
    if info["kind"] != job["kind"] or info["fingerprint"] != job["summary"].get("fingerprint"):
        raise ValueError("实验结果摘要不一致")
    for path, field in (("code.zip", "code_zip"), ("result.json.gz", "output")):
        if not (folder / path).is_file() or sha(folder / path) != info[field]:
            raise ValueError("代码或报告已丢失，无法归档")
    with ZipFile(folder / "code.zip") as archive:
        hashes = {n: sha256(archive.read(n)).hexdigest() for n in archive.namelist()}
        if "requirements.txt" not in hashes or digest(hashes) != job["summary"]["code"]:
            raise ValueError("环境锁缺失或源码摘要与原始登记不符")
    if info["code"] != job["summary"]["code"] or info["data"] != job["summary"]["version"]:
        raise ValueError("版本标识不匹配")
    for path, expected in (required or {}).items():
        if hashes.get(path) != expected:
            raise ValueError(
                f"来源 {job['id']} 的 {path} 缺失或已变化。请用当前代码按同版数据重跑策略，"
                "共享资金组合须使用新回测编号重建后再开模拟账户。"
            )
    return info


def retain(ident):
    with store.db() as db:
        db.execute("set local statement_timeout=0")
        parent = store.one(db, "select kind,payload from jobs where id=%s", (ident,))
        deps = sorted(parent["payload"].get("weights", {})) if parent["kind"] == "portfolio" else []
        rows = db.execute(
            "select * from jobs where id=any(%s) order by id for update",
            ([ident, *deps],),
        ).fetchall()
        if len(rows) != 1 + len(deps) or any(r["state"] != "succeeded" for r in rows):
            raise ValueError("任务或依赖未完成、已到期，无法完整归档")
        outputs = {r["id"]: verify(r) for r in rows}
        versions = {m["data"] for m in outputs.values()}
        if len(versions) != 1 or (deps and None in versions):
            raise ValueError("组合与策略的数据版本不一致")
        version = outputs[ident]["data"]
        doc = manifest(version) if version else None
        if doc:
            try:
                verify_files(doc["content"]["sizes"], object_path)
            except ValueError as exc:
                raise ValueError(f"归档失败，研究数据分区不完整。{exc}") from exc
        for job in rows:
            folder = store.output(job)
            if doc:
                atomic(folder / "snapshot.json", doc)
            if not job["archived"]:
                db.execute("update jobs set archived=true, expires=null where id=%s", (job["id"],))
                store.log(
                    db,
                    job["id"],
                    "用户长期归档" if job["id"] == ident else "跟随组合长期归档 " + ident,
                )
    return {**outputs[ident], "dependencies": deps}
