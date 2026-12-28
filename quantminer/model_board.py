"""Manual research baselines. Reuse experiment artifacts and the existing record log.

An entry selects a reference for subsequent research. It is deliberately never
consulted by the order, allocation, model fitting or account settlement modules.
"""

from __future__ import annotations

from typing import Literal

from psycopg.types.json import Jsonb
from pydantic import Field

from quantminer import store
from quantminer.runtime import digest, now
from quantminer.spec import Strict

KIND = "model_event"
MIN_COMMON = 20
ID = r"^[a-f0-9]{32}$"


class Decision(Strict):
    baseline: str = Field(pattern=ID)
    candidate: str = Field(pattern=ID)
    action: Literal["register", "adopt", "restore"]
    previous: str | None = Field(None, pattern=ID)
    proof: str = Field(pattern="^[a-f0-9]{64}$")
    reason: str = Field(min_length=1, max_length=1800)
    confirmed: bool = Field(strict=True)


def identity(config):
    """Only algorithm choices may differ within a comparison."""
    return digest({k: config[k] for k in ("model", "training", "refit_days")})


def recipe_key(config, code):
    from quantminer.challenger import VARIANT

    fixed = {k: v for k, v in config.items() if k not in VARIANT | {"end", "version"}}
    return digest(["model-track/1", code, fixed])


def proof(pair):
    # Bind the approval to exact results, inputs, dates and comparison rule.
    return digest(
        [
            "paired-research-v1",
            MIN_COMMON,
            {
                k: pair[k]
                for k in (
                    "track",
                    "baseline",
                    "candidate",
                    "code",
                    "version",
                    "outputs",
                    "horizon",
                    "validation_end",
                    "rebalance",
                    "matured",
                    "pending",
                    "mismatched_dates",
                    "paired",
                )
            },
            [(r["key"], r["fingerprint"]) for r in pair["roles"]],
        ]
    )


def target(pair, idx):
    record = pair["roles"][idx]
    return {
        "id": pair["candidate" if idx else "baseline"],
        "key": record["key"],
        "name": record["title"],
        "model": record["model"],
        "version": pair["version"],
        "fingerprint": record["fingerprint"],
        "through": pair["series"][-1]["date"],
    }


def plan(pair, previous):
    """Recomputed server-side both before display and under lock at submission."""
    left, right = target(pair, 0), target(pair, 1)
    current, backup = (previous["active"], previous["restore"]) if previous else (None, None)
    blockers = []
    actions = []
    if not all(pair["archived"]):
        blockers.append("请先手动长期归档两份回测。")
    if previous is None:
        if not blockers:
            actions.append("register")
    elif (
        backup
        and previous["action"] == "adopt"
        and current["id"] == right["id"]
        and previous["baseline"] == left["id"]
        and previous["proof"] == proof(pair)
    ):
        if not blockers:
            actions.append("restore")
    else:
        if current["key"] != left["key"]:
            blockers.append("所选基线与已登记模型的算法、参数或重训规则不同。")
        if left["through"] < current["through"]:
            blockers.append("本次比较的样本外窗口结束过早。")
        if left["through"] == current["through"] and left["version"] != current["version"]:
            blockers.append("相同截止日的数据版已经改变，请保留原版或扩展观察窗口。")
        if pair["mismatched_dates"]:
            blockers.append("有只在一侧调仓的日期，请先核对交易限制。")
        if not pair["paired"] or any(r["common"] < MIN_COMMON for r in pair["paired"]):
            blockers.append(f"每个池至少需要 {MIN_COMMON} 个已到期且双方均有效的共同调仓日。")
        if not blockers:
            actions.append("adopt")
    return {
        "proof": proof(pair),
        "actions": actions,
        "blockers": blockers,
        "active": current,
        "restore": backup,
        "minimum": MIN_COMMON,
    }


def transition(pair, previous, decision):
    request = plan(pair, previous)
    if not decision.confirmed or not decision.reason.strip():
        raise ValueError("请核对范围、填写依据并由本人明确确认")
    if (decision.baseline, decision.candidate) != (
        pair["baseline"],
        pair["candidate"],
    ) or decision.proof != request["proof"]:
        raise ValueError("复核证据不符，请刷新模型比较")
    if decision.action not in request["actions"]:
        raise ValueError("当前不允许此操作。" + " ".join(request["blockers"]))
    if decision.action == "restore":
        active, backup = request["restore"], None
    elif decision.action == "register":
        active, backup = target(pair, 0), None
    else:
        active, backup = target(pair, 1), request["active"]
    return {
        "action": decision.action,
        "track": pair["track"],
        "previous": decision.previous,
        "reason": decision.reason.strip(),
        "at": now(),
        "proof": decision.proof,
        "baseline": pair["baseline"],
        "candidate": pair["candidate"],
        "version": pair["version"],
        "code": pair["code"],
        "active": active,
        "restore": backup,
        "before": request["active"],
        "pending": pair["pending"],
        "matured": pair["matured"],
        "paired": pair["paired"],
        "minimum": MIN_COMMON,
        "outputs": pair["outputs"],
        "scope": "research_only",
        "step": previous["step"] + 1 if previous else 1,
    }


def history(c, group, limit=12):
    return c.execute(
        """select id,body from records where kind=%s and body->>'track'=%s
                   order by (body->>'step')::bigint desc limit %s""",
        (KIND, group, limit),
    ).fetchall()


def describe(pair):
    with store.db() as c:
        records = history(c, pair["track"])
    latest = records[0] if records else {}
    return {
        **plan(pair, latest.get("body")),
        "previous": latest.get("id"),
        "history": [
            {k: r["body"][k] for k in ("action", "active", "at", "step", "reason", "proof")}
            for r in records
        ],
    }


def record(decision):
    """Serialize decisions per research recipe. No last-write-wins or in-place edits."""
    from quantminer.challenger import review
    from quantminer.series_http import slot

    with slot():
        pair = review(decision.baseline, decision.candidate)
    with store.db() as c:
        c.execute(
            "select pg_advisory_xact_lock(hashtext(%s))",
            (store.SCHEMA + ".board." + pair["track"],),
        )
        newest = history(c, pair["track"], 1)
        latest = newest[0] if newest else {}
        if latest.get("id") != decision.previous:
            raise ValueError("已有新的审核决定，请重新查看本组对照")
        body = transition(pair, latest.get("body"), decision)
        required = sorted({pair["baseline"], pair["candidate"], body["active"]["id"]})
        jobs = c.execute(
            """select * from jobs where id=any(%s)
                           order by id for share""",
            (required,),
        ).fetchall()
        if len(jobs) != len(required) or any(
            not r["archived"] or r["state"] != "succeeded" for r in jobs
        ):
            raise ValueError("来源必须维持归档状态")
        if any(r["summary"]["code"] != pair["code"] for r in jobs):
            raise ValueError("归档代码版本已变更")
        if decision.action == "restore":
            from quantminer.lineage import verify

            run = next(r for r in jobs if r["id"] == body["active"]["id"])
            info = verify(run)
            if (
                info["data"] != body["active"]["version"]
                or info["fingerprint"] != body["active"]["fingerprint"]
            ):
                raise ValueError("需恢复的原始归档已变化")
        return store.one(
            c,
            "insert into records(kind,id,body) values (%s,%s,%s) returning *",
            (KIND, store.key(), Jsonb(body)),
        )
