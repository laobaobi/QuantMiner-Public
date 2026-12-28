"""The sole order and cash engine is vn.py Alpha 4.5.0.

An adapter enforces local research assumptions before delegating each accepted
order to BacktestingEngine.cross_order. No brokerage or gateway is constructed.
"""

import math
from collections import defaultdict
from datetime import datetime, date, time
from decimal import Decimal, ROUND_HALF_UP

import polars as pl
from vnpy.alpha import AlphaStrategy, BacktestingEngine
from vnpy.trader.constant import Direction, Exchange, Interval
from vnpy.trader.object import BarData

from quantminer import dividends, fund_terms
from quantminer.performance import breadth


def vt(code):
    return code[:-3] + (".SSE" if code.endswith(".SH") else ".SZSE")


def ticked(price, tick):
    return float(Decimal(str(price)).quantize(Decimal(str(tick)), rounding=ROUND_HALF_UP))


def shifted(price, change, tick):
    # Half-tick boundaries must be exact *before* rounding (e.g. 4.35 x 0.90).
    return ticked(Decimal(str(price)) * (1 + Decimal(str(change))), tick)


def traded(row):
    return (
        (row.get("volume") or 0) > 0
        and row.get("is_trading") is not False
        and row.get("status") not in ("suspended", "delisted")
    )


def grid(code, group):
    return 0.01 if group == "stock" else 0.001


def lot(code, group):
    return (200, 1) if group == "stock" and code.startswith("688") else (100, 100)


def round_lot(q, code, group):
    minimum, step = lot(code, group)
    return math.floor(q / step) * step if q >= minimum else 0


def limit_ratio(code, group, day, risk):
    """Model assumptions. Not an exchange rulebook or a broker execution guarantee."""
    if group != "stock":
        return 0.10
    if code.startswith("688") or (code.startswith("30") and day >= date(2020, 8, 24)):
        return 0.20
    return 0.05 if risk else 0.10


class Instruments:
    def __init__(self, groups):
        self.groups = groups

    def load_contract_setttings(self):
        # Spelling is the upstream vn.py 4.5.0 API.
        return {
            vt(k): {"size": 1, "pricetick": grid(k, g), "long_rate": 0.0, "short_rate": 0.0}
            for k, g in self.groups.items()
        }


class AllocationStrategy(AlphaStrategy):
    def on_init(self):
        pass

    def on_bars(self, bars):
        pass

    def on_trade(self, trade):
        pass


class Account(BacktestingEngine):
    def __init__(self, spec, groups):
        super().__init__(Instruments(groups))
        self.spec = spec
        self.groups = groups.copy()
        self.set_parameters(
            [vt(k) for k in groups],
            Interval.DAILY,
            datetime.combine(spec.start, time()),
            datetime.combine(spec.end, time()),
            capital=spec.capital,
        )
        self.add_strategy(AllocationStrategy, {}, pl.DataFrame())
        self.strategy.on_init()
        self.positions = self.strategy.pos_data
        self.last = {}
        self.pending = {}
        self.rejected = []
        self.fills = []
        self.receivables = []
        self.paid_today = []
        self.notes = set()
        self.last_factor = {}
        self.events_since_quote = set()
        self.awaiting_mark = set()
        self.retired = set()
        self.exceptions = []
        self.entitlements = []
        self.ledger = []
        self.daily = []
        self.stopped = False
        self.peak = spec.capital

    def qty(self, code):
        return self.positions.get(vt(code), 0)

    def held(self):
        return {k for k in self.last if self.qty(k) > 0}

    def equity(self):
        return (
            self.cash
            + sum(self.last[k] * self.qty(k) for k in sorted(self.held()))
            + sum(x["amount"] for x in self.receivables)
        )

    def target(self, day, targets, bars):
        if self.pending:
            raise ValueError("上批模拟委托尚未处理")
        self.datetime = datetime.combine(day, time(15, 0))
        equity = self.equity()
        if sum(item["weight"] for item in targets.values()) > 1.000000001:
            raise ValueError("总目标仓位超过 100%")
        for code in sorted(self.held() | targets.keys()):
            if code in self.retired:
                continue
            group = self.groups[code]
            price = self.last.get(code)
            if not price:
                raise ValueError("无法按当日收盘价计算手数 " + code)
            w = targets.get(code, {}).get("weight", 0.0)
            if not math.isfinite(w) or not 0 <= w <= 1.000000001:
                raise ValueError("非有限或越界的目标权重")
            if (
                w > 0
                and self.spec.trade_band
                and abs(self.qty(code) * price / equity - w) < self.spec.trade_band
            ):
                continue
            qty = round_lot(equity * w / price, code, group)
            delta = qty - self.qty(code)
            if delta and qty:
                delta = math.copysign(round_lot(abs(delta), code, group), delta)
            if not delta:
                continue
            limit = price * (1 + math.copysign(0.5, delta))
            if self.spec.costs.execution == "limit":
                side = 1 if delta > 0 else -1
                limit = price * (1 + side * self.spec.costs.limit_bps / 10000)
            self.submit(code, day, int(delta), limit, (bars.get(code) or {}).get("volume", 0))

    def submit(self, code, day, delta, limit, volume):
        self.datetime = datetime.combine(day, time(15))
        op = self.strategy.buy if delta > 0 else self.strategy.sell
        oid = op(vt(code), limit, abs(delta))[0]
        self.pending[code] = {
            "order": oid,
            "signal": str(day),
            "delta": delta,
            "limit": self.limit_orders[oid].price,
            "volume": volume or 0,
        }

    def event(self, day, code, actions):
        """Recognize gross dividends on ex-date, spend only after recorded payment."""
        qty = self.qty(code)
        if not qty:
            return 0.0
        rule = fund_terms.after_split(day, code, actions) if actions else None
        basis = rule.units(qty) if rule else qty
        shares = qty
        due = None
        total = 0.0
        claims = []
        rows = []
        for row in actions:
            kind = row["action_type"]
            if kind not in {"cash_dividend", "bonus", "unit_split", "allotment"}:
                raise ValueError(f"{day} {code} 不支持的权益事件 {kind}")
            if kind == "cash_dividend" and not (
                row.get("cash_dividend") and 0 < row["cash_dividend"] < math.inf
            ):
                raise ValueError(f"{day} {code} 现金分红缺少有效金额")
            if kind == "allotment":
                raise ValueError(f"{day} {code} 涉及配股，缺认购选择，停止回测")
            if kind == "unit_split":
                shares = basis if rule else shares * row["split_factor"]
            if kind == "bonus":
                shares += qty * ((row["bonus_ratio"] or 0) + (row["transfer_ratio"] or 0))
            cash = basis * (row.get("cash_dividend") or 0)
            if cash:
                if kind != "cash_dividend":
                    raise ValueError(f"{day} {code} 非现金事件混入股息，暂停核对")
                item = dividends.claim(day, code, basis, row)
                total += item["amount"]
                claims.append(item)
                due = item["due"]
            if not math.isfinite(shares) or shares <= 0:
                raise ValueError("除权比例无效 " + code)
            raw_date = row.get("ex_date", day)
            details = {"original_date": str(raw_date)} if raw_date != day else {}
            if rule:
                details.update(dividend_units=basis if cash else None, notice=rule.notice)
            rows.append(
                {
                    "date": str(day),
                    "code": code,
                    "kind": kind,
                    "gross": cash,
                    "before": qty,
                    "after": basis if rule else math.floor(shares + 1e-7),
                    **details,
                    "payment": str(due) if cash and due else None,
                    "evidence": row.get("payment_source"),
                    "status": "待核实到账日" if cash and not due else "已登记",
                }
            )
        if math.floor(shares + 1e-7) < 1:
            raise ValueError("拆并份额不足或比例无效，需核对现金补偿 " + code)
        if claims and any(not r["due"] for r in claims):
            self.notes.add("缺支付日或来源的股息先记应收，核实后才转可用现金。")
        self.receivables.extend(claims)
        self.entitlements.extend(rows)
        if shares != qty:
            self.positions[vt(code)] = math.floor(shares + 1e-7)
            if rule:
                self.notes.add(f"{day} {code} 按公告先拆分再分红，账户碎份向上取整后再分账。")
            else:
                self.notes.add("送转及拆分按除权日调整，碎股向下取整。")
        return total

    def _reject(self, day, code, reason):
        item = self.pending[code]
        self.strategy.cancel_order(item["order"])
        self.rejected.append(
            {
                "date": str(day),
                "code": code,
                "qty": item["delta"],
                "reason": reason,
                "signal": item["signal"],
            }
        )

    def _fill(self, day, code, row, window):
        item = self.pending[code]
        spec = self.spec
        costs = spec.costs.as_of(day)
        group = self.groups[code]
        tick = grid(code, group)
        buy = item["delta"] > 0
        ref = row.get("pre_close") or self.last.get(code)

        def reject(msg):
            self._reject(day, code, msg)

        if not traded(row) or not ref or ref <= 0 or not math.isfinite(ref):
            return reject("无可交易行情")
        if group == "stock" and (
            row.get("status") != "normal"
            or (buy and spec.exclude_st and row.get("risk_warning") is not False)
        ):
            return reject("交易状态或风险标记不满足要求")
        if group != "stock":
            if row.get("status") not in (None, "normal"):
                return reject("基金状态异常")
            if row.get("status") is None or row.get("is_trading") is None:
                if spec.confirmed_etf_status:
                    return reject("缺少基金交易状态，严格模式不成交")
                self.notes.add("部分 ETF 缺少交易状态，以当日成交记录作为研究假设。")
        ref = float(ref)
        ratio = limit_ratio(code, group, day, row.get("risk_warning"))
        upper = shifted(ref, ratio, tick)
        lower = shifted(ref, -ratio, tick)
        mode = costs.execution
        # For an opening order, capacity is lagged. Do not size from closing volume.
        stamp = time(9, 30)
        volume = item["volume"]
        px = row["open"]
        if mode == "close":
            px = row["close"]
            stamp = time(15)
        if mode == "vwap":
            px = (row.get("amount") or 0) / row["volume"]
            volume = row["volume"]
            stamp = time(15)
        if mode in ("twap", "window_vwap"):
            if not window:
                return reject("执行窗口分钟数据缺失")
            px, volume = window
            stamp = time.fromisoformat(costs.window_to)
        if not px or not math.isfinite(px) or px <= 0:
            return reject("价格不可用")
        if mode in ("twap", "window_vwap", "vwap") and not (
            row["low"] - tick <= px <= row["high"] + tick
        ):
            return reject("量价口径不符")
        if (buy and px >= upper - 1e-9) or (not buy and px <= lower + 1e-9):
            return reject("执行价触及模拟涨跌停")
        if px < lower - tick or px > upper + tick:
            return reject("超出配置的价格限制")
        amount = min(abs(item["delta"]), int(volume * costs.participation))
        if not buy:
            amount = min(amount, self.qty(code))
        if buy or amount != self.qty(code):
            amount = round_lot(amount, code, group)
        if amount <= 0:
            return reject("流动性或交易单位限制")

        def price_for(qty):
            slip = (costs.slippage_bps + costs.impact_bps * math.sqrt(qty / max(1, volume))) / 10000
            return min(upper, max(lower, shifted(px, slip if buy else -slip, tick)))

        execution = price_for(amount)
        tax_rate = costs.sell_tax_bps / 10000 if not buy and group == "stock" else 0
        transfer = costs.transfer_bps / 10000 if group == "stock" else 0
        rate = costs.commission_bps / 10000
        if buy:
            # At the exact cash boundary binary division loses whole lots:
            # (1005.01 - 5) / 1.00001 is slightly less than 1000 as a float.
            cash = Decimal(str(self.cash))
            transfer_rate = Decimal(str(costs.transfer_bps)) / 10000 if group == "stock" else 0
            commission_rate = Decimal(str(costs.commission_bps)) / 10000
            capacity = min(
                cash / (1 + commission_rate + transfer_rate),
                (cash - Decimal(str(costs.min_commission))) / (1 + transfer_rate),
            )
            cost_price = Decimal(str(execution))
            if amount * cost_price > capacity:
                if costs.impact_bps:
                    # Buy price is nondecreasing with size. Find the largest funded
                    # lot at *its own* impacted price, including minimum commission.
                    step = lot(code, group)[1]
                    lo, hi = 0, amount // step
                    while lo + 1 < hi:
                        mid = (lo + hi) // 2
                        if mid * step * Decimal(str(price_for(mid * step))) <= capacity:
                            lo = mid
                        else:
                            hi = mid
                    amount = round_lot(lo * step, code, group)
                    execution = price_for(amount)
                else:
                    amount = round_lot(int(capacity // cost_price), code, group)
            if amount <= 0:
                return reject("现金不足")
        price_limit = item["limit"]
        if (buy and execution > price_limit) or (not buy and execution < price_limit):
            return reject("超过委托限价")
        turnover = execution * amount
        commission = max(turnover * rate, costs.min_commission)
        tax = turnover * tax_rate
        fees = commission + tax + turnover * transfer
        if not buy and self.cash + turnover < fees:
            return reject("可用现金无法覆盖费用")
        sid = vt(code)
        self.datetime = datetime.combine(day, stamp)
        self.long_rates[sid] = self.short_rates[sid] = fees / turnover
        # The order is already checked against this instrument's configured band.
        # Feed the eligible execution quote to the native open matcher. Rebase its
        # built-in +/-10% check for this order only. Raw market bars are immutable.
        self.pre_closes[sid] = upper / 1.1 if buy else lower / 0.9
        self.bars[sid] = BarData(
            symbol=code[:6],
            exchange=Exchange.SSE if code.endswith("SH") else Exchange.SZSE,
            datetime=self.datetime,
            interval=Interval.DAILY,
            open_price=execution,
            high_price=execution,
            low_price=execution,
            close_price=execution,
            volume=amount,
            gateway_name=self.gateway_name,
        )
        oid = item["order"]
        order = self.active_limit_orders[oid]
        order.volume = amount
        waiting = self.active_limit_orders
        self.active_limit_orders = {oid: order}
        before = self.trade_count
        try:
            super().cross_order()
        finally:
            if oid not in self.active_limit_orders:
                waiting.pop(oid, None)
            self.active_limit_orders = waiting
        if before == self.trade_count:
            return reject("vn.py 未成交")
        trade = self.trades[next(reversed(self.trades))]
        if (
            trade.price != execution
            or trade.volume != amount
            or (trade.direction == Direction.LONG) != buy
        ):
            raise AssertionError("vn.py 成交对账不一致")
        # vn.py debits nominal and commission separately using floats. Clear
        # arithmetic dust only when the decimal all-in budget was exactly spent.
        if (
            buy
            and abs(self.cash) <= 4 * math.ulp(turnover)
            and amount * Decimal(str(execution)) == capacity
        ):
            self.cash = 0.0
        signed = amount if buy else -amount
        fill = {
            "date": str(day),
            "signal": item["signal"],
            "code": code,
            "qty": signed,
            "group": group,
            "price": trade.price,
            "reference": px,
            "amount": turnover,
            "fees": fees,
            "commission": commission,
            "tax": tax,
            "transfer": turnover * transfer,
            "slippage": signed * (trade.price - px),
            "order": item.get("prior_order", oid),
            "time": str(stamp),
            "cash": self.cash,
            "execution": mode,
            "reference_volume": volume,
            "requested": item["delta"],
            "price_limit": item["limit"],
        }
        self.fills.append(fill)
        if amount < abs(item["delta"]):
            self.rejected.append(
                {
                    "date": str(day),
                    "code": code,
                    "qty": item["delta"] - signed,
                    "signal": item["signal"],
                    "reason": "部分成交，余量当日撤销",
                }
            )
        if self.cash < -0.00001 or self.qty(code) < 0:
            raise AssertionError("禁止透支与卖空")

    def record(self, day, code, reason):
        self.exceptions.append({"date": str(day), "code": code, "reason": reason})
        self.notes.add(reason)

    def advance(self, day, bars, events, windows):
        # Reject even a stale tradable row after delisting. Do not rewrite
        # the caller's bars: independent sleeves can share the input.
        boundary = {
            c: r["delist_date"]
            for c, r in bars.items()
            if r.get("delist_date") and day >= r["delist_date"] and c not in self.retired
        }
        if boundary or self.retired:
            bars = {c: r for c, r in bars.items() if c not in boundary and c not in self.retired}
        # Invalid traded closes must not mutate cash or orphan newly bought positions.
        for c, r in bars.items():
            px = r.get("close")
            if traded(r) and (not px or px <= 0 or not math.isfinite(px)):
                raise ValueError(f"{day} {c} 成交行情缺少有效收盘价")
        self.retired.update(boundary)
        start_equity = self.equity()
        prev = {c: self.qty(c) * self.last[c] for c in sorted(self.held())}
        offset = len(self.fills)
        credits = defaultdict(float)
        for c, prior_value in prev.items():
            today = bars.get(c, {})
            prior = self.last_factor.get(c)
            if c in self.retired:
                if c in boundary:
                    self.record(
                        day,
                        c,
                        f"持仓于 {boundary[c]} 退市，缺少清算凭证。保留前值，回收价值未核实，净值仅供复核。",
                    )
            elif not today.get("close") or today["close"] <= 0:
                self.record(day, c, "持仓缺少有效收盘价，按前值扣除已确认权益估值。")
            elif not today.get("factor") and "factor" in today:
                self.record(day, c, "持仓缺少有效复权因子，权益变化待复核。")
            if events.get(c) and not traded(today):
                self.awaiting_mark.add(c)
            if c in self.awaiting_mark and traded(today):
                self.awaiting_mark.discard(c)
            if events.get(c) and (not today.get("factor") or c in self.awaiting_mark):
                self.events_since_quote.add(c)
            if today.get("factor") and c not in self.awaiting_mark:
                if prior and abs(today["factor"] / prior - 1) > 0.0005 and not events.get(c):
                    if c in self.events_since_quote:
                        self.notes.add(
                            "两条复权记录之间存在权益事件，已按事件日记账，变动幅度仍需核对。"
                        )
                    else:
                        self.record(day, c, "复权变动超过 5 bp 且缺对应权益事件，原价损益待复核。")
                self.events_since_quote.discard(c)
            if events.get(c):
                credits[c] = self.event(day, c, events[c])
            if events.get(c) and c in self.awaiting_mark:
                # A suspended source can carry the old close, a rounded ex-rights
                # reference or no mark at all. Never subtract the dividend twice.
                mark = (prior_value - credits[c]) / self.qty(c)
                if mark <= 0 or not math.isfinite(mark):
                    raise ValueError(f"{day} {c} 除权后估值无效")
                supplied = today.get("close")
                if supplied and supplied > 0:
                    half_tick = grid(c, self.groups[c]) / 2 + 1e-9
                    if supplied != self.last[c] and abs(supplied - mark) <= half_tick:
                        mark = supplied
                        self.notes.add("停牌期间采用已核对的除权参考价，不重复扣减权益。")
                    else:
                        self.record(
                            day, c, "停牌期间收盘价未经确认，按前值扣除权益估值至恢复交易。"
                        )
                self.last[c] = mark
        for c in sorted(self.pending, key=lambda k: (self.pending[k]["delta"] > 0, k)):
            if self.pending[c]["signal"] >= str(day):
                raise ValueError("不得同日成交收盘后信号")
            if c in self.retired:
                self._reject(day, c, "已到退市边界，原委托取消，不模拟清算成交。")
            elif events.get(c):
                self._reject(day, c, "除权除息日原委托取消，等待下一次调仓")
            else:
                self._fill(day, c, bars.get(c, {}), windows.get(c))
        self.pending.clear()
        # The source gives a date, not the time a broker credits cash. A dividend
        # due today can fund the next session, never this morning's purchases.
        self.receivables, self.paid_today = dividends.settle(self.receivables, day)
        for item in self.paid_today:
            self.cash += item["amount"]
        if self.active_limit_orders:
            raise AssertionError("未释放挂单")
        # Do not keep dead tickers in each later iteration. Positions without a
        # quote still carry their preceding mark. Fresh prices supply new targets.
        self.last = {c: self.last[c] for c in prev}
        self.last_factor = {c: self.last_factor[c] for c in prev if c in self.last_factor}
        for c, r in bars.items():
            if c in self.awaiting_mark:
                continue
            if r.get("close") and r["close"] > 0 and math.isfinite(r["close"]):
                self.last[c] = r["close"]
            if r.get("factor"):
                self.last_factor[c] = r["factor"]
        held = self.held()
        self.events_since_quote.intersection_update(held)
        self.awaiting_mark.intersection_update(held)
        fills = {r["code"]: r for r in self.fills[offset:]}
        values = {c: self.qty(c) * self.last[c] for c in sorted(held)}
        changes = []
        equity = self.equity()
        for c in sorted(set(prev) | held | set(fills)):
            tr = fills.get(c, {})
            net = (
                values.get(c, 0)
                - prev.get(c, 0)
                + credits[c]
                - tr.get("price", 0) * tr.get("qty", 0)
                - tr.get("fees", 0)
            )
            basis = prev.get(c, 0) + (tr.get("amount", 0) if tr.get("qty", 0) > 0 else 0)
            position = {
                "date": str(day),
                "code": c,
                "group": self.groups[c],
                "qty": self.qty(c),
                "price": self.last[c],
                "value": values.get(c, 0),
                "pnl": net,
                "weight": values.get(c, 0) / equity,
                "basis": basis,
                "ret": net / basis if basis else 0,
                "dividend": credits[c],
                "fees": tr.get("fees", 0),
                "slippage": tr.get("slippage", 0),
            }
            changes.append(position)
            self.ledger.append(position)
        pnl = equity - start_equity
        if not math.isclose(
            sum(r["pnl"] for r in changes), pnl, abs_tol=max(1e-5, math.ulp(start_equity) * 100)
        ):
            raise AssertionError("逐证券净损益与账户权益对不上")
        self.peak = max(self.peak, equity)
        drawdown = equity / self.peak - 1
        if self.spec.drawdown_stop and drawdown <= -self.spec.drawdown_stop:
            self.stopped = True
        day_row = {
            "date": str(day),
            "cash": self.cash,
            "equity": equity,
            "pnl": pnl,
            "cumulative": equity - self.spec.capital,
            "return": pnl / start_equity,
            "drawdown": drawdown,
            "holdings": len(held),
            "receivable": sum(x["amount"] for x in self.receivables),
            "turnover": sum(x["amount"] for x in fills.values()) / start_equity,
            "fees": sum(x["fees"] for x in fills.values()),
            "slippage": sum(x["slippage"] for x in fills.values()),
            **breadth((p["pnl"], p["basis"]) for p in changes),
            "stopped": self.stopped,
        }
        self.daily.append(day_row)
        return day_row
