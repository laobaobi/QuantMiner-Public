"""A factor is an expression over an ordered (symbol, trade_date) panel.
Each expression runs once per distinct (factor name, window), over a single symbol.
"""

import math
import inspect
import re
from dataclasses import asdict, dataclass, field
from typing import Callable
import polars as pl

FIELDS = {
    "main_net_inflow": ("fund_flow", "主力净流入", "元", "实收后首个决策日可见"),
    "large_net_inflow": ("fund_flow", "大单净流入", "元", "实收后首个决策日可见"),
    "current_assets": ("financial_statement_items", "流动资产", "元", "已观测到的原始合并报表"),
    "current_debt": ("financial_statement_items", "流动负债", "元", "与流动资产同一报告期"),
    "operating_in": ("financial_statement_items", "经营现金流入", "元", "可见的原始合并现金流量表"),
    "operating_out": ("financial_statement_items", "经营现金流出", "元", "同一报告期的原值"),
    "intraday_rv": ("minute_bars_5m", "日内波动", "比例", "五分钟柱开收到收盘，48 个时点完整"),
    "late_volume": ("minute_bars_5m", "尾盘量占比", "比例", "最后 30 分钟成交量 / 全天成交量"),
    "midday_return": ("minute_bars_5m", "上午涨跌", "比例", "午间收盘 / 当日开盘 − 1"),
    "close": ("daily_bars", "原始收盘价", "元", "原始成交计价"),
    "open": ("daily_bars", "原始开盘价", "元", "下一交易日执行"),
    "high": ("daily_bars", "最高价", "元", "当日收盘后可用"),
    "low": ("daily_bars", "最低价", "元", "当日收盘后可用"),
    "amount": ("daily_bars", "成交金额", "元", "缺失保留空值"),
    "volume": ("daily_bars", "成交量", "股 / 份", "无成交不进入候选池"),
    "adj_close": (
        "daily_bars + adj_factors",
        "后复权收盘价",
        "元",
        "后复权价，ETF 可选含息研究序列，仅用于研究信号和标签",
    ),
    "ret": (
        "daily_bars + adj_factors",
        "单期收益率",
        "比例",
        "后复权收盘价相对上个可用收盘价的变化",
    ),
    "pe_ttm": ("valuation_metrics", "滚动市盈率", "倍", "非正值不计入盈利收益率"),
    "pb": ("valuation_metrics", "市净率", "倍", "空值保留；部分退市股无历史估值"),
    "total_mv": ("valuation_metrics", "总市值", "元", "部分采用历史股本估算，按来源核查"),
    "float_mv": ("valuation_metrics", "流通市值", "元", "部分由成交量与换手率估算"),
}
OPS = {
    "ts_sum": "最近 n 期之和，要求窗口完整",
    "ts_decay": "线性衰减均值，最近一期权重 n，最远一期权重 1",
    "ts_rank": "当前值在窗口中的百分位秩",
    "ts_std": "最近 n 期样本标准差",
    "ts_mean": "最近 n 期算术均值",
}


def ts_sum(x, n):
    return x.rolling_sum(n)


def ts_decay(x, n):
    # Weighted Polars kernels cannot process validity bitmaps. Restore nulls explicitly.
    full = x.is_not_null().cast(pl.UInt32).rolling_sum(n) == n
    return pl.when(full).then(
        x.cast(pl.Float64).fill_null(0.0).rolling_mean(n, weights=list(range(1, n + 1)))
    )


def ts_rank(x, n):
    return x.rolling_rank(n, method="average") / n


def ts_std(x, n):
    return x.rolling_std(n)


def ts_mean(x, n):
    return x.rolling_mean(n)


@dataclass(frozen=True)
class Parameter:
    """A bounded numeric keyword. The Python value fixes its numeric type."""

    title: str
    default: int | float
    low: int | float
    high: int | float
    lag: bool = False

    def __post_init__(self):
        if not self.title or not all(
            type(v) in {int, float} and math.isfinite(v)
            for v in (self.default, self.low, self.high)
        ):
            raise ValueError("因子参数须有名称和有限的数值范围")
        if self.lag and (type(self.default) is not int or self.low < 0 or self.high > 504):
            raise ValueError("回看长度仅允许 0 至 504 的整数")
        self.convert(self.default)

    def convert(self, value):
        if type(value) not in {float, int} or not self.low <= value <= self.high:
            raise ValueError(f"{self.title} 需要 {self.low} 至 {self.high} 的数值")
        if type(self.default) is int:
            if int(value) != value:
                raise ValueError(f"{self.title} 必须是整数")
            return int(value)
        return float(value) if value else 0.0

    def describe(self):
        return {**asdict(self), "integer": type(self.default) is int}


@dataclass(frozen=True)
class Definition:
    title: str
    category: str
    inputs: tuple[str, ...]
    formula: str
    compute: Callable
    private: bool = False
    parameters: dict[str, Parameter] = field(default_factory=dict)


REGISTRY: dict[str, Definition] = {}
ERRORS: dict[str, str] = {}


def factor(name, title, category, inputs, formula, *, private=True, parameters=None):
    """Trusted local Python files only. The browser never executes uploaded code."""

    def register(fn):
        if (
            not re.fullmatch("[a-z][a-z0-9_]{0,47}", name)
            or name in REGISTRY
            or not inputs
            or set(inputs) - FIELDS.keys()
        ):
            raise ValueError(f"重复因子或缺少字段定义 {name}")
        args = dict(parameters or {})
        if len(args) > 8 or any(
            not re.fullmatch("[a-z][a-z0-9_]{0,19}", key) or not isinstance(p, Parameter)
            for key, p in args.items()
        ):
            raise ValueError("参数名无效或数量超过 8 个")
        inspect.signature(fn).bind(20, **{k: v.default for k, v in args.items()})
        REGISTRY[name] = Definition(title, category, tuple(inputs), formula, fn, private, args)
        return fn

    return register


def catalog():
    return [
        {
            "name": key,
            "title": d.title,
            "category": d.category,
            "inputs": d.inputs,
            "formula": d.formula,
            "private": d.private,
            "source": inspect.getsource(d.compute),
            "parameters": {k: p.describe() for k, p in d.parameters.items()},
        }
        for key, d in REGISTRY.items()
    ]


@factor("momentum", "价格动量", "趋势", ["adj_close"], "P(t) / P(t−n) − 1", private=False)
def momentum(n):
    px = pl.col("adj_close")
    return px / px.shift(n) - 1


@factor("reversal", "短期反转", "趋势", ["adj_close"], "1 − P(t) / P(t−n)", private=False)
def reversal(n):
    return -momentum(n)


@factor("low_vol", "低波动", "风险", ["ret"], "−std(r, n)", private=False)
def low_vol(n):
    return -ts_std(pl.col("ret"), n)


@factor("relative_volume", "相对成交量", "量价", ["volume"], "V(t) / mean(V, n)", private=False)
def relative_volume(n):
    vol = pl.col("volume").cast(pl.Float64)
    return vol / ts_mean(vol, n)


@factor("trend", "均线偏离", "趋势", ["adj_close"], "P(t) / mean(P, n) − 1", private=False)
def trend(n):
    p = pl.col("adj_close")
    return p / ts_mean(p, n) - 1


@factor("decay", "衰减收益", "趋势", ["ret"], "线性加权日收益", private=False)
def decay(n):
    return ts_decay(pl.col("ret"), n)


@factor(
    "illiquidity", "价格冲击", "量价", ["ret", "amount"], "−mean(|r| / 成交额, n)", private=False
)
def illiquidity(n):
    return -ts_mean(pl.col("ret").abs() / pl.col("amount"), n)


@factor("earnings_yield", "盈利收益率", "估值", ["pe_ttm"], "1 / PE_TTM，限正值", private=False)
def earnings_yield(n):
    return pl.when(pl.col("pe_ttm") > 0).then(1 / pl.col("pe_ttm"))


@factor("book_value", "账面市值比", "估值", ["pb"], "1 / PB，限正值", private=False)
def book_value(n):
    return pl.when(pl.col("pb") > 0).then(1 / pl.col("pb"))


@factor("small_cap", "小市值", "规模", ["total_mv"], "−ln(总市值)", private=False)
def small_cap(n):
    return pl.when(pl.col("total_mv") > 0).then(-pl.col("total_mv").log())


@factor("intraday_calm", "日内低波动", "日内", ["intraday_rv"], "−√Σ ln(C₅/O₅)²", private=False)
def intraday_calm(n):
    return -pl.col("intraday_rv")


@factor(
    "closing_volume", "尾盘活跃度", "日内", ["late_volume"], "V(14:30,15:00] / V(日)", private=False
)
def closing_volume(n):
    return pl.col("late_volume")


@factor(
    "morning_return", "上午收益", "日内", ["midday_return"], "P(11:30) / P(开) − 1", private=False
)
def morning_return(n):
    return pl.col("midday_return")


@factor(
    "capital_balance",
    "主力净流入",
    "资金",
    ["main_net_inflow"],
    "主力资金净额，按实际到达时间",
    private=False,
)
def capital_balance(n):
    return pl.col("main_net_inflow")


@factor(
    "liquidity_ratio",
    "流动比率",
    "财务",
    ["current_assets", "current_debt"],
    "流动资产 / 流动负债",
    private=False,
)
def liquidity_ratio(n):
    return pl.when(pl.col("current_debt") > 0).then(
        pl.col("current_assets") / pl.col("current_debt")
    )


@factor(
    "operating_cover",
    "经营现金流入覆盖率",
    "财务",
    ["operating_in", "operating_out"],
    "经营流入 / 经营流出",
    private=False,
)
def operating_cover(n):
    return pl.when(pl.col("operating_out") > 0).then(
        pl.col("operating_in") / pl.col("operating_out")
    )


def arguments(f):
    if f.name not in REGISTRY:
        if f.params:
            raise ValueError("未注册的因子 " + f.name)
        return {}
    declared = REGISTRY[f.name].parameters
    extra = f.params.keys() - declared.keys()
    if extra:
        raise ValueError("未声明的因子参数 " + ", ".join(sorted(extra)))
    return {k: p.convert(f.params.get(k, p.default)) for k, p in declared.items()}


def required_rows(f):
    args = arguments(f)
    extra = sum(args[key] for key, p in REGISTRY[f.name].parameters.items() if p.lag)
    return f.window + 1 + extra


def requested(spec):
    flat = {}
    for pool in spec.pools.values():
        for f in pool.factors or spec.factors:
            if f.name not in REGISTRY:
                raise ValueError("未注册的因子 " + f.name)
            flat[f.label] = f
    return flat


def columns(spec):
    return {x for f in requested(spec).values() for x in REGISTRY[f.name].inputs}


def calculate(frame, spec, scope=None):
    from quantminer.materialize import derive

    exprs = {}
    for key, f in requested(spec).items():
        expr = REGISTRY[f.name].compute(f.window, **arguments(f))
        if not set(expr.meta.root_names()) <= set(REGISTRY[f.name].inputs):
            raise ValueError("未声明输入 " + key)
        if REGISTRY[f.name].compute.__module__ != __name__:
            # Also check the owner's chosen window and parameters before a cache hit.
            from quantminer.factor_check import check_prefix

            check_prefix(expr, key, warmup=required_rows(f))
        exprs[key] = expr.over("symbol").cast(pl.Float64).alias(key)
    frame = frame.sort("symbol", "trade_date").with_columns(
        (pl.col("adj_close") / pl.col("adj_close").shift(1).over("symbol") - 1).alias("ret"),
        pl.int_range(1, pl.len() + 1).over("symbol").alias("age"),
    )
    return derive(frame, exprs, scope).with_columns(
        pl.col("ret").rolling_std(20, min_samples=5).over("symbol").alias("volatility")
    )
