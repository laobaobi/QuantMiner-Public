"""Settlement of unit conversions on exchange holidays and compound fund actions."""

from bisect import bisect_left
from dataclasses import dataclass
from datetime import date
from math import isclose


@dataclass(frozen=True)
class DistributionAfterSplit:
    """Pinned fund notice. Round the registered account once, before allocating sleeves."""

    registered: date
    ratio: float
    cash_per_new_unit: float
    notice: str

    def units(self, quantity):
        from decimal import ROUND_CEILING, Decimal

        units = Decimal(int(quantity)) * Decimal(str(self.ratio))
        return int(units.to_integral_value(rounding=ROUND_CEILING))


# Only identify published terms. Neither the amount nor a payment date is filled
# from a notice. The data version must provide the economically matching actions.
AFTER_SPLIT: dict[tuple[str, date], DistributionAfterSplit] = {}


def align_conversions(rows, sessions):
    """Calendar for the ledger, including halted open-market days. Retain raw ex_date."""
    for row in rows:
        original = row["ex_date"]
        index = bisect_left(sessions, original)
        if index == len(sessions):
            continue
        session = sessions[index]
        if original != session and row["action_type"] != "unit_split":
            raise ValueError(f"{original} {row['symbol']} 非交易日权益缺少登记依据，暂停记账")
        yield session, row


def after_split(day, code, actions):
    """Cash per old unit and cash per converted unit are not interchangeable."""
    rule = AFTER_SPLIT.get((code, day))
    kinds = {r["action_type"] for r in actions}
    if not rule and not {"cash_dividend", "unit_split"} <= kinds:
        return None
    if not rule or kinds != {"cash_dividend", "unit_split"} or len(actions) != 2:
        raise ValueError(f"{day} {code} 同期拆分与分红缺少完整依据，未推定分红份额")
    by_kind = {r["action_type"]: r for r in actions}
    split, cash = by_kind["unit_split"], by_kind["cash_dividend"]
    if (
        not rule.registered < split.get("ex_date", day) <= day
        or cash.get("ex_date", day) != day
        or any(r.get("symbol", code) != code for r in actions)
        or not isclose(split.get("split_factor") or 0, rule.ratio, rel_tol=0, abs_tol=1e-10)
        or not isclose(
            cash.get("cash_dividend") or 0, rule.cash_per_new_unit, rel_tol=0, abs_tol=1e-10
        )
        or split.get("cash_dividend")
        or cash.get("split_factor", 1) != 1
        or any(
            r.get(key)
            for r in actions
            for key in ("bonus_ratio", "transfer_ratio", "allotment_ratio")
        )
    ):
        raise ValueError(f"{day} {code} 份额折算或现金条款与已核对的公告不符")
    return rule
