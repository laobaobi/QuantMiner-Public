"""Build note-to-research links at read time. A relation is stored only at its source."""

from __future__ import annotations

import re

from quantminer import store
from quantminer.notefiles import UID
from quantminer.runtime import digest

FACTOR = re.compile(r"factor:([a-zA-Z][\w]{0,63})")
STRATEGY = re.compile("strategy:([a-f0-9]{32})")


def factor_key(item):
    """Identifier of the declared definition, not its complete runtime environment."""
    return (
        "factor:"
        + item["name"]
        + "@"
        + digest({k: item[k] for k in ("name", "source", "inputs", "parameters")})
    )


def targets(conn, keys):
    """Resolve current note aliases and concrete, possibly historical, document IDs."""
    ids = set()
    aliases = []
    result = {}
    for raw in keys:
        original, _, pin = raw.partition("@")
        if UID.fullmatch(original):
            ids.add(original)
        elif original.startswith("note:") and UID.fullmatch(original[5:]):
            aliases.append(original[5:])
        elif m := STRATEGY.fullmatch(original):
            ids.add(m[1])
        elif m := FACTOR.fullmatch(original):
            result[raw] = {"kind": "factor", "id": m[1], "pin": pin}
    if not ids and not aliases:
        return result
    docs = conn.execute(
        """
        select id,title,metadata->>'note_id' uid from papers p where id=any(%s::text[])
        or (metadata->>'note_id'=any(%s::text[]) and not exists
        (select 1 from papers n where n.metadata->>'previous'=p.id))
    """,
        (sorted(ids), aliases),
    ).fetchall()
    for row in docs:
        target = {"id": row["id"], "title": row["title"], "kind": "paper"}
        if row["id"] in ids:
            result[row["id"]] = target
        if row["uid"] in aliases:
            result["note:" + row["uid"]] = target
    ids -= result.keys()
    if ids:
        raw_ids = sorted(ids)
        rows = conn.execute(
            """
            select id,body->>'title' title,kind,rev from records
             where kind in ('strategy','view','recipe','review') and id=any(%s::text[])
            union all select id,payload->>'title','experiment',null from jobs
             where kind in ('evaluate','backtest','portfolio') and id=any(%s::text[])
            union all select id,name,'account',null from accounts where id=any(%s::text[])
        """,
            (raw_ids, raw_ids, raw_ids),
        ).fetchall()
        for item in rows:
            result[item["id"]] = item
            if item["kind"] == "strategy":
                for k in keys:
                    token, _, pin = k.partition("@")
                    if token == "strategy:" + item["id"]:
                        result[k] = {**item, "pin": pin}
    return {k: result[k] for k in keys if k in result}


def links(subject):
    """Current backlinks, exact forward references, and one revision on either side."""
    if not (UID.fullmatch(subject) or FACTOR.fullmatch(subject) or STRATEGY.fullmatch(subject)):
        raise ValueError("请输入笔记、实验、策略或因子的标识")
    with store.db() as conn:
        conn.execute("set transaction isolation level repeatable read, read only")
        meta = {}
        successor = None
        keys = [subject]
        if UID.fullmatch(subject):
            paper = conn.execute("select metadata from papers where id=%s", (subject,)).fetchone()
            if paper:
                meta = paper["metadata"]
                if meta.get("note_id"):
                    keys.append("note:" + meta["note_id"])
                successor = conn.execute(
                    "select id,title from papers where metadata->>'previous'=%s", (subject,)
                ).fetchone()
            else:
                keys.append("strategy:" + subject)
        if m := STRATEGY.fullmatch(subject):
            keys.append(m[1])
        inbound = conn.execute(
            """
            select p.id,p.title,p.kind,
              array_agg(distinct k.link order by k.link) matches
            from papers p
            cross join lateral jsonb_array_elements_text(
                coalesce(p.metadata->'note_links',p.metadata->'related','[]'::jsonb)
            ) as k(link)
            where split_part(k.link,'@',1)=any(%s::text[])
              and not exists(select 1 from papers n where n.metadata->>'previous'=p.id)
            group by p.id,p.title,p.kind,p.created order by p.created desc,p.id
            limit 501
        """,
            (keys,),
        ).fetchall()
        selected = meta.get("note_links", meta.get("related", []))
        outgoing = targets(conn, selected)
    return {
        "subject": subject,
        "inbound": inbound[:500],
        "more": len(inbound) > 500,
        "links": [{"key": k, **outgoing.get(k, {"kind": "missing"})} for k in selected],
        "previous": meta.get("previous"),
        "next": successor,
    }
