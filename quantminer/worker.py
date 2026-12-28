"""Persistent worker supervisor. One child per job isolates native library memory."""

import os
import sys
import socket
import subprocess
from datetime import datetime
from time import monotonic, sleep
import traceback
import signal

from quantminer import store
from quantminer.runtime import ROOT, SH, require_data, atomic
from quantminer.artifacts import write, read_result, snapshot_code, expire


def compute(job, progress):
    k = job["kind"]
    p = job["payload"]
    if k in ("backtest", "evaluate"):
        from quantminer.research import run
        from quantminer.spec import Experiment

        return run(Experiment.model_validate(p), progress, evaluation_only=k == "evaluate"), None
    if k == "portfolio":
        from quantminer.portfolio import Mix, combine

        return combine(Mix.model_validate(p), read_result, progress), None
    if k in ("paper", "paper_open"):
        from quantminer.paper import run_paper

        return run_paper(p, progress, k == "paper_open")
    if k == "freeze":
        from quantminer.versions import freeze

        return freeze(progress, expected=p.get("expected")), None
    if k == "validate":
        from quantminer.versions import reader
        from quantminer.quality import inspect
        from datetime import date

        progress(15, "逐分区检查文件摘要")
        with reader(p["version"], verify=True) as lake:
            progress(78, "检查交易状态、复权和财务可见性")
            result = inspect(lake, date.fromisoformat(p["day"]))
        if result["state"] != "passed":
            raise ValueError("交易日审核未通过 " + str(result.get("reason", result.get("counts"))))
        return {**result, "version": p["version"], "day": p["day"]}, None
    if k in ("daily", "repair"):
        from quantminer.operations import update

        return update(job, progress), None
    if k == "document":
        from quantminer.knowledge import ingest

        return ingest(p, progress), None
    raise ValueError("未知任务类型")


def child(job):
    def progress(v, m):
        store.progress(job, v, m)

    try:
        require_data()
        if job["kind"] in ("evaluate", "backtest") and job["payload"].get("_replay"):
            from quantminer.replay import execute

            result, hashes, original = execute(job, progress)
            meta = write(job, result, hashes, original)
            commit = None
        else:
            hashes = snapshot_code()
            result, commit = compute(job, progress)
            meta = write(job, result, hashes)
        summary = {
            "code": meta["code"],
            "fingerprint": meta["fingerprint"],
            "version": meta["data"],
        }
        if "summary" in result:
            summary.update(result["summary"])
        else:
            summary.update(
                {
                    k: v
                    for k, v in result.items()
                    if k
                    in (
                        "status",
                        "date",
                        "account",
                        "days",
                        "equity",
                        "passages",
                        "as_of",
                        "day",
                        "state",
                        "dag",
                        "paper",
                    )
                }
            )
        if "mix" in result:
            summary["mix"] = result["mix"]["mode"]
            summary["sleeves"] = len(result.get("strategies", {}))
        if k := result.get("spec"):
            summary["benchmark_code"] = k.get("benchmark")
            if result.get("evaluation"):
                summary["model"] = k["model"]
                summary["evaluations"] = {
                    g: {
                        "rank_ic": v["rank_ic"],
                        "coverage": v["coverage"],
                        "feature_ic": v["factor_ic"],
                        "date": v["latest_date"],
                        "validation_mse": (v.get("model") or {}).get("validation_mse"),
                    }
                    for g, v in result["evaluation"].items()
                }
        store.finish(job, "succeeded", summary, callback=commit)
    except store.Cancelled:
        store.finish(job, "cancelled")
    except Exception as e:
        traceback.print_exc()
        atomic(store.output(job) / "failure.log", traceback.format_exc().encode())
        msg = (
            str(e)[:350]
            if isinstance(e, (ValueError, KeyError, RuntimeError))
            else type(e).__name__ + "，请查本机工作进程日志"
        )
        store.finish(job, "failed", error=msg)


def capacity():
    free_mb = (
        int(next(l for l in open("/proc/meminfo") if l.startswith("MemAvailable:")).split()[1])
        / 1024
    )
    t = datetime.now(SH)
    # Preserve headroom in the production daily window. Existing jobs finish normally.
    reserved = 19 * 60 + 15 <= t.hour * 60 + t.minute < 21 * 60 + 30 and t.weekday() < 5
    return (0 if free_mb < 5300 else 1 if reserved or free_mb < 14500 else 2), (
        1 if reserved else 4
    )


def serve(once=False):
    require_data()
    store.init()
    owner = socket.gethostname() + "-" + str(os.getpid()) + "-" + store.key()[:8]
    active = True

    def stop(*args):
        nonlocal active
        active = False

    signal.signal(signal.SIGTERM, stop)
    next_clean = 0
    while active:
        try:
            if monotonic() > next_clean:
                expire()
                next_clean = monotonic() + 3600
            n, max_priority = capacity()
            job = store.claim(owner, n, max_priority)
            if job:
                proc = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "quantminer.worker",
                        "--child",
                        job["id"],
                        owner,
                        str(job["attempt"]),
                    ],
                    cwd=ROOT,
                )
                while proc.poll() is None:
                    try:
                        proc.wait(timeout=12)
                    except subprocess.TimeoutExpired:
                        store.heartbeat(owner, job)
                if proc.returncode:
                    cur = store.lookup(job["id"])
                    if cur["owner"] == owner and cur["state"] == "running":
                        store.finish(job, "failed", error="计算进程退出 " + str(proc.returncode))
            elif not once:
                sleep(3)
        except Exception:
            traceback.print_exc()
            if once:
                raise
            sleep(10)
        if once:
            return


if __name__ == "__main__":
    if len(sys.argv) == 5 and sys.argv[1] == "--child":
        job = store.lookup(sys.argv[2])
        if (
            job["owner"] != sys.argv[3]
            or job["state"] != "running"
            or job["attempt"] != int(sys.argv[4])
        ):
            raise SystemExit(2)
        child(job)
    else:
        serve("--once" in sys.argv)
