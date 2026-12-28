"""PostgreSQL control plane. No writes to the Airflow schema."""

import re
import uuid
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from quantminer.runtime import DSN, SCHEMA, HOME, require_data

JOBS = (
    "evaluate",
    "backtest",
    "portfolio",
    "paper",
    "freeze",
    "repair",
    "daily",
    "validate",
    "document",
    "paper_open",
)
SAFE_REPLAY = ("evaluate", "backtest", "portfolio", "freeze", "validate")
OUTPUT = HOME / "runs"


@contextmanager
def db():
    with psycopg.connect(
        DSN,
        row_factory=dict_row,
        options=f"-c search_path={SCHEMA},pg_catalog -c statement_timeout=15000 -c lock_timeout=5000",
    ) as conn:
        yield conn


def init():
    require_data()
    with db() as c:
        c.execute("select pg_advisory_xact_lock(hashtext(%s))", (SCHEMA + ".migration",))
        c.execute(f"create schema if not exists {SCHEMA}")
        c.execute(Path(__file__).with_name("control.sql").read_text())


def key():
    return uuid.uuid4().hex


def one(c, q, params=()):
    r = c.execute(q, params).fetchone()
    if r is None:
        raise KeyError("记录不存在或状态已变更")
    return r


def fetch(kind, ident):
    with db() as c:
        return one(c, "select * from records where kind=%s and id=%s", (kind, ident))


def records(kind):
    with db() as c:
        return c.execute(
            "select * from records where kind=%s order by updated desc limit 500", (kind,)
        ).fetchall()


def save(kind, ident, data, version=None):
    with db() as c:
        if not ident:
            return one(
                c,
                "insert into records(kind,id,body) values(%s,%s,%s) returning *",
                (kind, key(), Jsonb(data)),
            )
        row = c.execute(
            """update records set body=%s,rev=rev+1,updated=now()
                where kind=%s and id=%s and rev=%s returning *""",
            (Jsonb(data), kind, ident, version),
        ).fetchone()
        if not row:
            raise ValueError("记录已更新，请重新加载再编辑")
        return row


def log(c, ident, msg):
    c.execute("insert into journal(job_id,message) values (%s,%s)", (ident, str(msg)[:600]))


def queue(kind, payload, request_id, priority=2):
    from quantminer.runtime import digest

    if kind not in JOBS or not re.fullmatch("[a-zA-Z0-9_-]{8,80}", request_id):
        raise ValueError("无效请求标识或任务类型")
    ident = key()
    signature = digest([kind, payload])
    with db() as c:
        c.execute("select pg_advisory_xact_lock(hashtext(%s))", (SCHEMA + ".enqueue",))
        old = c.execute(
            "select id,signature from jobs where request_id=%s", (request_id,)
        ).fetchone()
        if old:
            if old["signature"] != signature:
                raise ValueError("请求标识已经用于其他参数")
            return old["id"]
        existing = c.execute(
            "select id from jobs where signature=%s and state in ('queued','running')", (signature,)
        ).fetchone()
        if existing:
            return existing["id"]
        c.execute(
            """insert into jobs(id,request_id,signature,kind,priority,payload)
                values(%s,%s,%s,%s,%s,%s)""",
            (ident, request_id, signature, kind, priority, Jsonb(payload)),
        )
        log(c, ident, "已加入队列")
    return ident


def lookup(ident):
    with db() as c:
        return one(c, "select * from jobs where id=%s", (ident,))


def job_rows(limit=100):
    with db() as c:
        return c.execute(
            """select id,kind,priority,state,progress,stage,attempt,created,started,finished,archived,
             expires,cancel_requested,error,summary,payload->>'title' as title,payload->>'version' as version
             from jobs order by created desc limit %s""",
            (limit,),
        ).fetchall()


def cancel(ident):
    with db() as c:
        r = one(c, "select kind,state from jobs where id=%s for update", (ident,))
        if r["state"] == "queued":
            c.execute(
                "update jobs set state='cancelled',finished=now(),stage='已取消' where id=%s",
                (ident,),
            )
        elif r["state"] == "running" and r["kind"] in SAFE_REPLAY:
            c.execute("update jobs set cancel_requested=true where id=%s", (ident,))
        else:
            raise ValueError("该任务已结束或正在更新持久数据，不能强行中断")
        log(c, ident, "请求取消")


def recover(c):
    """Never replay a potentially committed side effect without reconciliation."""
    stale = c.execute("""select id,kind,attempt,cancel_requested from jobs where state='running' and
        lease_until < now() for update skip locked""").fetchall()
    for r in stale:
        state = "queued" if r["kind"] in SAFE_REPLAY and r["attempt"] < 3 else "failed"
        if r["cancel_requested"]:
            state = "cancelled"
        msg = (
            "执行进程失联，请检查上次结果"
            if state == "failed"
            else "租约过期，已重新排队"
            if state == "queued"
            else "已取消"
        )
        c.execute(
            """update jobs set state=%s,owner=null,lease_until=null,stage=%s,error=%s,
            finished=case when %s='queued' then null else now() end where id=%s""",
            (state, msg, msg if state == "failed" else None, state, r["id"]),
        )
        log(c, r["id"], msg)


def claim(owner, capacity=1, max_priority=4):
    with db() as c:
        c.execute("select pg_advisory_xact_lock(hashtext(%s))", (SCHEMA + ".dispatch",))
        recover(c)
        c.execute(
            """insert into workers(name,heartbeat) values(%s,now()) on conflict(name)
            do update set heartbeat=now()""",
            (owner,),
        )
        running = one(c, "select count(*) as n from jobs where state='running'")["n"]
        if running >= capacity:
            return None
        r = c.execute(
            """with candidate as (select id from jobs where state='queued' and priority<=%s
           order by priority,created for update skip locked limit 1)
           update jobs j set state='running',owner=%s,attempt=j.attempt+1,started=now(),stage='准备环境',progress=1,
           lease_until=now()+interval '120 seconds' from candidate where j.id=candidate.id returning j.*""",
            (max_priority, owner),
        ).fetchone()
        if r:
            log(c, r["id"], "已认领，第 " + str(r["attempt"]) + " 次")
        return r


def heartbeat(owner, job=None):
    with db() as c:
        c.execute("update workers set heartbeat=now() where name=%s", (owner,))
        if job:
            return one(
                c,
                """update jobs set lease_until=now()+interval '120 seconds'
               where id=%s and state='running' and owner=%s and attempt=%s returning cancel_requested""",
                (job["id"], owner, job["attempt"]),
            )["cancel_requested"]


class Cancelled(Exception):
    pass


def progress(job, value, message):
    with db() as c:
        if one(
            c,
            """update jobs set progress=greatest(progress,%s),stage=%s
            where id=%s and owner=%s and attempt=%s and state='running' returning cancel_requested""",
            (int(value), message, job["id"], job["owner"], job["attempt"]),
        )["cancel_requested"]:
            raise Cancelled()
        log(c, job["id"], message)


def finish(job, state, summary=None, error=None, callback=None):
    with db() as c:
        record = one(
            c,
            """select * from jobs where id=%s and state='running' and owner=%s and
              attempt=%s for update""",
            (job["id"], job["owner"], job["attempt"]),
        )
        if record["cancel_requested"]:
            state = "cancelled"
        if state == "succeeded" and callback:
            callback(c)
        msg = {"succeeded": "完成", "failed": "失败", "cancelled": "已取消"}[state]
        c.execute(
            """update jobs set state=%s,progress=case when %s='succeeded' then 100 else progress end,
          stage=%s,error=%s,summary=%s,finished=now(),lease_until=null,owner=null,
          expires=now()+interval '7 days' where id=%s""",
            (state, state, msg, error, Jsonb(summary or {}), job["id"]),
        )
        log(c, job["id"], error or msg)


def output(job):
    if not re.fullmatch("[a-f0-9]{32}", job["id"]) or not isinstance(job["attempt"], int):
        raise ValueError("无效任务")
    return OUTPUT / job["id"] / str(job["attempt"])
