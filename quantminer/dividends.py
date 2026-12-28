"""One non-tradable claim per cash event, in the account and each owning sleeve.

Keep the ex-date and the original position even after sale. Newly published
information can change liquidity from the current settlement close onwards.
It cannot change an old statement, a gross dividend, or an earlier order.
"""

from collections import defaultdict
from datetime import date
from math import fsum, isclose, isfinite


from quantminer.fund_terms import after_split


def payable(ex_day, event):
    """A vendor date without provenance is not evidence of a payment."""
    due = event.get("payment_date")
    source = event.get("payment_source")
    if type(due) is date and due >= ex_day and isinstance(source, str) and source.strip():
        return str(due), source.strip()
    return None, None


def claim(ex_day, code, qty, event):
    from cnequity.domain.evidence_rules import PAYMENT_EVIDENCE

    due, source = payable(ex_day, event)
    rate = event["cash_dividend"]
    if not qty or qty <= 0 or not rate or rate <= 0 or not isfinite(rate * qty):
        raise ValueError(f"{ex_day} {code} 股息金额或权益数量无效")
    return {
        "code": code,
        "ex_date": str(ex_day),
        "quantity": qty,
        "terms": {name: event.get(name) for name in PAYMENT_EVIDENCE.terms},
        "due": due,
        "amount": qty * rate,
        "source": source,
    }


def settle(items, day):
    """Release at close, after fills. Missing legacy evidence is never inferred."""
    pending = []
    payments = []
    stamp = str(day)
    for item in items:
        if (
            item.get("due")
            and item["due"] <= stamp
            and item.get("source")
            and item.get("ex_date")
            and item["ex_date"] <= item["due"]
            and item.get("confirmed_on", stamp) <= stamp
        ):
            payments.append(item)
        else:
            pending.append(item)
    return pending, payments


def symbols(book):
    """A shareholder can have a receivable without still holding shares."""
    return {
        r["code"]
        for b in (book, book.get("shadow", {}))
        for r in b.get("receivables", ())
        if r.get("code") and r.get("ex_date")
    }


def _by_key(items):
    by = {}
    for r in items:
        if not r.get("ex_date"):
            continue  # Old records have no safe join key and remain unchanged.
        key = r["code"], r["ex_date"]
        if key in by:
            raise ValueError(f"{key[1]} {key[0]} 重复应收，未推进结算")
        terms = r["terms"]
        if not isclose(
            r["amount"], r["quantity"] * terms["cash_dividend"], abs_tol=1e-8, rel_tol=1e-12
        ):
            raise ValueError(f"{key[1]} {key[0]} 账面应收与除息日持仓不符")
        by[key] = r
    return by


def refresh(outstanding, sleeves, events, through, version, previous):
    """Reconcile a private copy of the book before any orders are processed.

    Only change the payment fields. Identity is the native cash-action key,
    with a separate exact match on the pinned DaTa economic terms.
    """
    from cnequity.domain.evidence_rules import PAYMENT_EVIDENCE

    account = _by_key(outstanding)
    parts = defaultdict(list)
    for book in sleeves.values():
        for key, item in _by_key(book["due"]).items():
            parts[key].append(item)
    if sleeves and account.keys() != parts.keys():
        raise ValueError("组合与子策略应收权益标识不符，未推进结算")
    updates = []
    for (code, stamp), item in account.items():
        ex_day = date.fromisoformat(stamp)
        if not stamp <= previous < str(through):
            raise ValueError(f"{stamp} {code} 原应收日期超过账本边界")
        owners = parts.get((code, stamp), [])
        if sleeves and (
            sum(r["quantity"] for r in owners) != item["quantity"]
            or not isclose(
                item["amount"], fsum(r["amount"] for r in owners), abs_tol=1e-8, rel_tol=1e-12
            )
            or any(
                r.get(k) != item.get(k)
                for r in owners
                for k in ("due", "source", "terms", "confirmed_on", "confirmed_version")
            )
        ):
            raise ValueError(f"{stamp} {code} 组合与子策略应收不符，未推进结算")
        rows = [
            r for r in events.get(ex_day, {}).get(code, ()) if r["action_type"] == "cash_dividend"
        ]
        if not rows and not item.get("due"):
            continue
        if len(rows) != 1:
            raise ValueError(f"{stamp} {code} 支付证据缺失或重复，未推进结算")
        [event] = rows
        after_split(ex_day, code, events[ex_day][code])
        if (
            event.get("symbol", code) != code
            or event.get("ex_date", ex_day) != ex_day
            or item["terms"] != {k: event.get(k) for k in PAYMENT_EVIDENCE.terms}
        ):
            raise ValueError(f"{stamp} {code} 原分红条款已变，未推进结算")
        due, source = payable(ex_day, event)
        if item.get("due"):
            if not item.get("source") or item["due"] != due:
                raise ValueError(f"{stamp} {code} 既有支付日与新证据不符，未推进结算")
            continue
        if due:
            fields = {
                "due": due,
                "source": source,
                "confirmed_on": str(through),
                "confirmed_version": version,
            }
            updates.append((item, owners, fields))
    for item, owners, fields in updates:
        for r in [item, *owners]:
            r.update(fields)
    return [item.copy() for item, _, _ in updates]
