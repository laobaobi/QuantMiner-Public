"""Daily virtual account. Only the Postgres paper ledger is writable."""

from copy import deepcopy
from datetime import date
from psycopg.types.json import Jsonb
from quantminer import dividends, store
from quantminer.spec import Experiment
from quantminer.execution import Account, vt
from quantminer.signals import evaluate
from quantminer.panel import load_panel
from quantminer.research import inputs, BarIndex, ranks_for, history_for, uses_views, without_views
from quantminer.legs import aggregate, Attribution, strategy_sequence
from quantminer.allocation import allocate, due
from quantminer.versions import manifest


def list_accounts():
    with store.db() as c:
        return c.execute("select * from accounts order by created desc").fetchall()


def account_row(ident):
    with store.db() as c:
        return store.one(c, "select * from accounts where id=%s", (ident,))


def statements(ident):
    with store.db() as c:
        return c.execute(
            "select * from statements where account=%s order by trade_day", (ident,)
        ).fetchall()


def history(ident):
    with store.db() as c:
        return c.execute(
            "select * from account_events where account=%s order by seq desc", (ident,)
        ).fetchall()


def event(c, ident, day, action, revision, context):
    c.execute(
        """insert into account_events(account,effective_after,action,revision,context)
        values(%s,%s,%s,%s,%s)""",
        (ident, day, action, revision, Jsonb(context)),
    )


def control_book(book, state, revision):
    """Apply the same operator instruction to both paths, against their own positions."""
    cancel = {}
    if state in ("paused", "stopped", "liquidate"):
        cancel = book["pending"].copy()
    elif state == "reduce":
        cancel = {k: r for k, r in book["pending"].items() if r["delta"] > 0}
    for k in cancel:
        del book["pending"][k]
    if state == "active":
        book["force_rebalance"] = True
    if state == "liquidate":
        if "split" in book:
            book["split"]["external"] = {}
        for code, qty in book["qty"].items():
            if qty:
                book["pending"][code] = {
                    "signal": book["date"],
                    "order": "exit-" + str(revision) + "-" + code,
                    "delta": -int(qty),
                    "limit": book["last"][code] * 0.5,
                    "volume": book.get("volume", {}).get(code, 0),
                }
    return cancel


def control(ident, state, revision, reason=""):
    if state not in ("active", "paused", "stopped", "reduce", "liquidate", "daily_on", "daily_off"):
        raise ValueError("未知模拟账户状态")
    with store.db() as c:
        row = store.one(c, "select * from accounts where id=%s for update", (ident,))
        if row["state"] == "stopped" or row["revision"] != revision:
            raise ValueError("账户已冻结或版本已变更")
        if state in ("daily_on", "daily_off"):
            c.execute(
                "update accounts set auto_settle=%s,revision=revision+1,updated=now() where id=%s",
                (state == "daily_on", ident),
            )
            event(c, ident, row["book"]["date"], state, revision + 1, {"reason": reason})
            return
        mode = state if state in ("reduce", "liquidate") else "normal"
        status = "active" if mode != "normal" else state
        book = row["book"]
        cancel = control_book(book, state, revision)
        if "shadow" in book:
            control_book(book["shadow"], state, revision)
        c.execute(
            """update accounts set state=%s,mode=%s,book=%s,revision=revision+1,updated=now()
                     where id=%s""",
            (status, mode, Jsonb(book), ident),
        )
        event(
            c,
            ident,
            book["date"],
            state,
            revision + 1,
            {
                "before": row["state"],
                "mode": row["mode"],
                "reason": reason,
                "revoked": cancel,
                "remaining": len(book["pending"]),
            },
        )


def encode(account, day, steps, version):
    owned = account.held() | account.pending.keys()
    return {
        "date": str(day),
        "steps": steps,
        "version": version,
        "peak": account.peak,
        "cash": account.cash,
        "equity": account.equity(),
        "last": {c: account.last[c] for c in sorted(owned)},
        "factors": {c: account.last_factor[c] for c in sorted(owned) if c in account.last_factor},
        "events_since_quote": sorted(account.events_since_quote),
        "awaiting_mark": sorted(account.awaiting_mark),
        "retired": sorted(account.retired & owned),
        "exceptions": account.exceptions,
        "groups": {c: account.groups[c] for c in sorted(owned)},
        "qty": {c: account.qty(c) for c in sorted(owned)},
        "pending": account.pending,
        "receivables": account.receivables,
        "stopped": account.stopped,
        "notes": sorted(account.notes),
        "order_count": account.limit_order_count,
        "trade_count": account.trade_count,
    }


def resume(account, book):
    account.cash = book["cash"]
    account.peak = book["peak"]
    account.last.update(book["last"])
    account.last_factor.update(book.get("factors", {}))
    account.events_since_quote.update(book.get("events_since_quote", []))
    account.awaiting_mark.update(book.get("awaiting_mark", []))
    account.retired.update(book.get("retired", []))
    account.exceptions.extend(book.get("exceptions", []))
    account.notes.update(book["notes"])
    account.receivables.extend(deepcopy(book["receivables"]))
    account.stopped = book["stopped"]
    account.limit_order_count = book["order_count"]
    account.trade_count = book["trade_count"]
    for code, qty in book["qty"].items():
        account.positions[vt(code)] = qty
    # Restoring a vn.py order must not consume a fresh id on every restart.
    # The JSON order of securities is immaterial; gaps after cancellations stay intact.
    sequence = book["order_count"]
    for code, item in book["pending"].items():
        gateway, _, oid = item["order"].rpartition(".")
        if gateway == account.gateway_name and oid.isdecimal():
            if (
                not 1 <= int(oid) <= book["order_count"]
                or item["order"] in account.active_limit_orders
            ):
                raise ValueError("模拟委托编号重复或越界")
            account.limit_order_count = int(oid) - 1
        else:
            account.limit_order_count = sequence
            sequence += 1
        account.submit(
            code, date.fromisoformat(item["signal"]), item["delta"], item["limit"], item["volume"]
        )
        account.pending[code]["prior_order"] = item["order"]
    account.limit_order_count = sequence


def schedule_settlements(day, version):
    """Idempotent, opt-in settlement after a verified Airflow close. Never forecasts a missing day."""
    queued = []
    if manifest(version)["content"]["as_of"] != str(day):
        raise ValueError("模拟结算日期与研究版本不符")
    for row in list_accounts():
        if not row["auto_settle"] or row["state"] == "stopped" or row["book"]["date"] >= str(day):
            continue
        ident = row["id"]
        req = f"auto-{ident}-{row['revision']}-{day}"
        payload = {"id": ident, "revision": row["revision"], "at": str(day), "version": version}
        queued.append(store.queue("paper", payload, req, 1))
    return queued


def strategy_code(strategies, *, source=None, version=None):
    """Freeze all selected expression semantics; a draft edit cannot silently change a live simulation."""
    from quantminer.factors import arguments, requested, REGISTRY
    from quantminer.runtime import digest
    from quantminer.origin import implementation

    files = implementation(strategies, source=source, version=version)
    functions = {
        key: {
            label: REGISTRY[f.name].compute(f.window, **arguments(f)).meta.serialize(format="json")
            for label, f in requested(spec).items()
        }
        for key, spec in strategies.items()
    }
    return digest([functions, files])


def planned(base, legs, book, version, end, progress, *, source=None):
    strategies = (
        {name: Experiment.model_validate(exp) for name, exp in legs["strategies"].items()}
        if legs
        else {"single": base}
    )
    code = strategy_code(strategies, source=source, version=version)
    if book.get("strategy_code", code) != code:
        raise ValueError(
            "账户使用的因子实现已变化，请先重新回测，再建立新模拟账户。原账本保持不变。"
        )
    prior = dict(book.get("groups", {}))
    for name, group in book.get("shadow", {}).get("groups", {}).items():
        if prior.setdefault(name, group) != group:
            raise ValueError("无观点对照与当前账户的证券分组不一致")
    groups = prior.copy()
    bars = {}
    dates = None
    plans = {}
    for i, (name, exp) in enumerate(sorted(strategies.items())):
        if (exp.model != "rank" or exp.holdout_only) and end <= exp.validation_end:
            raise ValueError("模拟交易必须在模型验证期之后")
        spec = exp.model_copy(update={"end": end, "version": version, "sensitivity": False})
        progress(8 + int(31 * i / len(strategies)), "逐日生成收盘信号 · " + spec.title)
        panel = load_panel(spec, min_sessions=1)
        if end not in panel.days:
            raise ValueError("请选择已发布的交易日")
        times = (
            [d for d in panel.days if book.get("date", "") < str(d) <= str(end)] if book else [end]
        )
        if dates is not None and times != dates:
            raise ValueError("策略交易日历不匹配")
        dates = times
        _, scores = evaluate(panel, spec, diagnostics=False)
        ranks, items = ranks_for(scores, spec, times)
        if any(c in groups and groups[c] != g for c, g in items.items()):
            raise ValueError("持仓或子策略分类发生变化，暂停结算并核对")
        groups.update(items)
        needed = set(items) | set(prior)
        ticks = BarIndex(panel, needed, begin=times[0])
        for d in times:
            bars.setdefault(d, {}).update(ticks.on(d, needed))
        del ticks
        history = history_for(panel, spec.risk_window)
        plans[name] = (spec, ranks, history)
        del scores, panel
    if not groups and not dividends.symbols(book):
        raise ValueError("无可用于模拟的资产")
    return plans, dates, groups, bars, code


def settle_path(
    spec,
    base,
    book,
    legs,
    plans,
    dates,
    days_at,
    version,
    code,
    groups,
    bars,
    events,
    windows,
    state,
    mode,
    progress,
):
    """Plan and settle one path. Commit only after all paths agree on their dates."""
    account = Account(spec, groups)
    if book:
        resume(account, book)
    steps = book.get("steps", 0)
    current = deepcopy(book.get("current", {}))
    if legs:
        from quantminer.budgets import adjust
        from quantminer.portfolio import Mix

        policy = Mix.model_validate(legs["mix"])
        weights = policy.weights
        split = Attribution(
            base.capital,
            weights,
            policy.priority,
            deepcopy(book.get("split")),
            sequence=strategy_sequence(legs["strategies"], weights),
        )
    learned = (
        dividends.refresh(
            account.receivables, split.books if legs else {}, events, days_at, version, book["date"]
        )
        if book
        else []
    )
    entries = []
    frozen = set(book.get("frozen", []))
    for i, day in enumerate(dates):
        if i % max(1, len(dates) // 14) == 0:
            progress(45 + int(50 * i / len(dates)), f"模拟结算 {day}")
        before = [
            len(x) for x in (account.fills, account.rejected, account.ledger, account.entitlements)
        ]
        for symbol in account.held():
            if symbol not in bars.get(day, {}):
                raise ValueError(f"{day} 持仓 {symbol} 无行情，未推进模拟账本")
        opening = sum(item["amount"] for item in account.receivables)
        daily = account.advance(day, bars.get(day, {}), events.get(day, {}), windows.get(day, {}))
        target = None
        budget = None
        if legs:
            split.close_day(day, account, events.get(day, {}), before[0])
            budget = adjust(split, account, policy, steps, day)
            weights = split.weights
        must_trade = account.stopped or mode == "liquidate"
        if state != "paused":
            changed = bool(budget)
            for name, (strategy, ranks, hist) in plans.items():
                held = account.held() if not legs else set(split.books[name]["qty"])
                if legs and strategy.drawdown_stop:
                    b = split.books[name]
                    eq = (
                        b["cash"]
                        + sum(t["amount"] for t in b["due"])
                        + sum(q * account.last[c] for c, q in b["qty"].items())
                    )
                    if eq / b["peak"] - 1 <= -strategy.drawdown_stop:
                        frozen.add(name)
                if must_trade or name in frozen:
                    current[name] = {}
                    changed = True
                elif due(
                    strategy,
                    steps,
                    day,
                    dates[i - 1] if i else date.fromisoformat(book["date"]) if book else None,
                ) or (i == 0 and book.get("force_rebalance")):
                    if day not in ranks:
                        account.notes.add(f"{day} {strategy.title} 无新信号，保留上次目标。")
                        continue
                    current[name] = allocate(strategy, day, ranks[day], held, hist)
                    changed = True
            if changed:
                target = (
                    aggregate(
                        current, weights, ceiling=policy.max_weight, exposure=policy.max_exposure
                    )
                    if legs
                    else current["single"]
                )
                if mode == "reduce":
                    for symbol in list(target):
                        if symbol not in account.held():
                            del target[symbol]
                        else:
                            value = account.qty(symbol) * account.last[symbol] / account.equity()
                            target[symbol]["weight"] = min(target[symbol]["weight"], value)
                account.target(day, target, bars.get(day, {}))
                if mode == "reduce" and any(x["delta"] > 0 for x in account.pending.values()):
                    raise AssertionError("只减仓账户出现买入意图")
                if legs:
                    split.plan(account, target)
        steps += 1
        entry = {
            "day": daily,
            "dividend_opening": opening,
            "targets": target,
            "trades": account.fills[before[0] :],
            "rejected": account.rejected[before[1] :],
            "positions": account.ledger[before[2] :],
            "events": account.entitlements[before[3] :],
        }
        if account.paid_today:
            entry["dividend_receipts"] = account.paid_today
        if day == days_at and learned:
            entry["payment_confirmations"] = learned
        if legs:
            entry["sleeves"] = split.snapshot(account)
            entry["budget"] = budget
        entries.append((day, entry))
    final = encode(account, days_at, steps, version)
    final.update(strategy_code=code, current=current, frozen=sorted(frozen))
    if legs:
        final["split"] = split.state
    final["volume"] = {
        c: (bars.get(days_at, {}).get(c) or {}).get("volume", 0) for c in final["qty"]
    }
    return final, entries


def run_paper(payload, progress, opening):
    state = "active"
    mode = "normal"
    days_at = date.fromisoformat(payload["at"])
    ident = payload["id"]
    if opening:
        base = Experiment.model_validate(payload["spec"])
        book = {}
        legs = payload.get("legs", {})
        revision = 0
        if not base.start <= days_at <= base.end:
            raise ValueError("建仓信号日超出实验期间")
    else:
        row = account_row(ident)
        state, mode = row["state"], row["mode"]
        if state == "stopped" or row["revision"] != payload["revision"]:
            raise ValueError("模拟账本已冻结或发生变化")
        base = Experiment.model_validate(row["spec"])
        book, legs, revision = row["book"], row["legs"], row["revision"]
        if days_at <= date.fromisoformat(book["date"]):
            raise ValueError("模拟账户已结算到该日")
    version = manifest(payload.get("version"))["version"]
    spec = base.model_copy(update={"end": days_at, "version": version, "sensitivity": False})
    plans, dates, groups, bars, code = planned(
        base,
        legs,
        book,
        version,
        days_at,
        progress,
        source=payload.get("source") if opening else None,
    )
    events, windows = inputs(version, spec, groups, dividends.symbols(book))
    paired = any(uses_views(plan[0]) for plan in plans.values())
    if book and paired != ("shadow" in book):
        raise ValueError("个人观点的对照状态缺失或不匹配，不能从当前权益补写历史")
    if paired and book:
        if any(
            book["shadow"].get(k) != book[k] for k in ("steps", "date", "version", "strategy_code")
        ):
            raise ValueError("两份模拟账本截至日或代码不同，未推进结算")

    def replay(booklet, signals, callback):
        return settle_path(
            spec,
            base,
            booklet,
            legs,
            signals,
            dates,
            days_at,
            version,
            code,
            groups,
            bars,
            events,
            windows,
            state,
            mode,
            callback,
        )

    first_progress = (lambda p, m: progress(45 + (p - 45) // 2, m)) if paired else progress
    final, entries = replay(book, plans, first_progress)
    if paired:
        plain = {k: (without_views(s), r, h) for k, (s, r, h) in plans.items()}
        shadow, benchmark = replay(
            book.get("shadow", {}),
            plain,
            lambda p, m: progress(70 + (p - 45) // 2, "无观点对照 · " + m),
        )
        final["shadow"] = shadow
        for (day, actual), (base_day, pure) in zip(entries, benchmark, strict=True):
            if day != base_day:
                raise ValueError("观点对照交易日不一致")
            actual["shadow"] = pure

    def commit(c):
        if opening:
            c.execute(
                "insert into accounts(id,name,state,spec,book,legs,origin,auto_settle) values(%s,%s,'active',%s,%s,%s,%s,%s)",
                (
                    ident,
                    payload["title"],
                    Jsonb(base.model_dump(mode="json")),
                    Jsonb(final),
                    Jsonb(legs),
                    payload.get("source"),
                    payload.get("auto_settle", False),
                ),
            )
        else:
            store.one(
                c,
                """update accounts set revision=revision+1,book=%s,updated=now()
                        where id=%s and revision=%s and state<>'stopped' returning id""",
                (Jsonb(final), ident, revision),
            )
        event(
            c,
            ident,
            days_at,
            "open" if opening else "settle",
            revision + 1,
            {
                "version": version,
                "days": len(entries),
                "equity": final["equity"],
                "mode": mode,
                "state": state,
            },
        )
        with c.cursor() as cursor:
            cursor.executemany(
                "insert into statements(account,trade_day,version,journal) values(%s,%s,%s,%s)",
                [(ident, day, version, Jsonb(entry)) for day, entry in entries],
            )

    return {
        "account": ident,
        "date": str(days_at),
        "equity": final["equity"],
        "days": len(entries),
        "trades": sum(len(r["trades"]) for _, r in entries),
        "mode": "paper",
        "version": version,
    }, commit
