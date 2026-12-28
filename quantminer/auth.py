"""Local session bootstrap. A CLI ticket is consumed once, then discarded."""

import argparse
import hashlib
import re
import secrets
from quantminer import store

COOKIE = "qm_local"
TTL = 12 * 3600


def hashed(raw):
    if not raw or not re.fullmatch("[A-Za-z0-9_-]{43}", raw):
        return None
    return hashlib.sha256(raw.encode("ascii")).hexdigest()


def issue(role="owner"):
    if role not in ("owner", "reader"):
        raise ValueError("无效角色")
    ticket = secrets.token_urlsafe(32)
    with store.db() as c:
        c.execute("delete from sessions where expires<now()")
        c.execute(
            "insert into sessions values(%s,%s,now()+interval '90 seconds')",
            (hashed(ticket), "ticket_" + role),
        )
    return ticket


def redeem(ticket):
    key = hashed(ticket)
    if key is None:
        return None
    with store.db() as c:
        row = c.execute(
            """delete from sessions where token_hash=%s and expires>now()
                and kind in ('ticket_owner','ticket_reader') returning kind""",
            (key,),
        ).fetchone()
        if not row:
            return None
        token = secrets.token_urlsafe(32)
        role = row["kind"][7:]
        c.execute(
            "insert into sessions values(%s,%s,now()+interval '12 hours')", (hashed(token), role)
        )
        return token, role


def role_of(token):
    key = hashed(token)
    if key is None:
        return None
    with store.db() as c:
        row = c.execute(
            """select kind from sessions where token_hash=%s and expires>now()
                 and kind in ('owner','reader')""",
            (key,),
        ).fetchone()
        return row["kind"] if row else None


def forget(token):
    with store.db() as c:
        c.execute("delete from sessions where token_hash=%s", (hashed(token),))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("ticket", "revoke"))
    parser.add_argument("--reader", action="store_true")
    args = parser.parse_args()
    if args.action == "ticket":
        print(issue("reader" if args.reader else "owner"))
    else:
        with store.db() as c:
            c.execute("delete from sessions")
