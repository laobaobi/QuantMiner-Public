"""Replay private, server-created source snapshots with the same dependency lock."""

from pathlib import Path
import os
import subprocess
import sys
import tempfile
import zipfile
import hashlib
from quantminer import store
from quantminer.runtime import ROOT, HOME, read, sha, digest, atomic
from quantminer.versions import manifest


def check(original):
    job = store.lookup(original)
    if job["kind"] not in ("backtest", "evaluate") or job["state"] != "succeeded":
        raise ValueError("原实验已不可用")
    folder = store.output(job)
    info = read(folder / "manifest.json")
    archive = folder / "code.zip"
    if (
        not info
        or sha(archive) != info["code_zip"]
        or sha(folder / "result.json.gz") != info["output"]
    ):
        raise ValueError("原实验缺少代码或结果，无法完整重放")
    with zipfile.ZipFile(archive) as z:
        hashes = {i.filename: hashlib.sha256(z.read(i)).hexdigest() for i in z.infolist()}
    if digest(hashes) != job["summary"]["code"] or info["data"] != job["payload"]["version"]:
        raise ValueError("原实验代码或数据摘要不匹配")
    if hashes["requirements.txt"] != sha(ROOT / "requirements.txt"):
        raise ValueError("环境锁已改变，请先在隔离环境恢复原版依赖")
    if job["payload"].get("tuning") and hashes.get("requirements.txt") != sha(
        ROOT / "requirements.txt"
    ):
        raise ValueError("选参环境已变化，请先还原选参扩展")
    manifest(info["data"])
    return job, hashes, archive


def enqueue(job, rid):
    check(job["id"])
    return store.queue(job["kind"], {**job["payload"], "_replay": job["id"]}, rid, 2)


def execute(job, progress):
    original, hashes, archive = check(job["payload"]["_replay"])
    progress(8, "校验原版源码、环境锁和研究版本")
    script = """
import json,sys
from pathlib import Path
from quantminer.research import run
from quantminer.spec import Experiment
from quantminer.runtime import dump
args=json.loads(Path('args.json').read_text())
result=run(Experiment.model_validate(args['payload']),evaluation_only=args['kind']=='evaluate')
Path('result.json').write_text(dump(result))
"""
    with tempfile.TemporaryDirectory(prefix="replay-", dir=HOME) as tmp:
        base = Path(tmp).resolve()
        with zipfile.ZipFile(archive) as z:
            for name in hashes:
                p = base / name
                if not p.resolve().is_relative_to(base) or name.startswith("/") or ".." in p.parts:
                    raise ValueError("原版路径不合法")
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(z.read(name))
        data = {k: v for k, v in original["payload"].items() if k != "_replay"}
        atomic(base / "args.json", {"payload": data, "kind": original["kind"]})
        progress(25, "使用原版 Python 研究逻辑重放")
        env = {**os.environ, "PYTHONPATH": str(base), "PYTHONDONTWRITEBYTECODE": "1"}
        subprocess.run([sys.executable, "-c", script], env=env, cwd=base, timeout=3600, check=True)
        report = read(base / "result.json")
    if report["fingerprint"] != original["summary"]["fingerprint"]:
        raise ValueError("重放结果与原版不一致，未认定为复现")
    progress(98, "报告与原版摘要一致")
    return report, hashes, archive
