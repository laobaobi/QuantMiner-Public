"""Public research inputs, independent of storage and UI."""

import math
import re
from datetime import date
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator, field_validator

POOLS = ("stock", "equity", "bond", "gold")
POOL_NAMES = dict(zip(POOLS, ["沪深 A 股", "股票 ETF", "债券 ETF", "黄金 ETF"], strict=True))
INDICES = {
    "000300.SH": "沪深300",
    "000905.SH": "中证500",
    "000852.SH": "中证1000",
    "399006.SZ": "创业板指",
    "000001.SH": "上证指数",
    "000016.SH": "上证50",
    "000688.SH": "科创50",
    "399001.SZ": "深证成指",
}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, validate_default=True)


class Factor(Strict):
    name: str = Field("momentum", pattern="^[a-z][a-z0-9_]{0,47}$")
    window: int = Field(20, ge=2, le=252)
    weight: float = Field(1, ge=-100, le=100)

    params: dict[str, int | float] = Field(default_factory=dict, max_length=8)

    @field_validator("params", mode="before")
    @classmethod
    def numeric(cls, value):
        if not isinstance(value, dict) or any(
            type(v) not in {int, float} or abs(v) > 1e12 for v in value.values()
        ):
            raise ValueError("参数只接受有限数字")
        return value

    @property
    def label(self):
        from quantminer.factors import arguments

        return f"{self.name}_{self.window}" + "".join(
            f"__{k}_{v}" for k, v in sorted(arguments(self).items())
        )


class Pool(Strict):
    budget: float = Field(1, ge=0, le=1)
    count: int = Field(10, ge=1, le=200)
    weight: Literal[
        "equal",
        "rank",
        "inverse_vol",
        "risk_parity",
        "market_cap",
        "score",
        "manual",
        "min_variance",
        "max_diversification",
        "mean_variance",
        "max_sharpe",
        "hrp",
        "cvar",
    ] = "equal"
    allocations: dict[str, float] = Field(default_factory=dict, max_length=6000)
    require_full: bool = False
    # An empty list means the historical, dynamic universe.
    declared: bool = False
    symbols: list[str] = Field(default_factory=list, max_length=6000)
    factors: list[Factor] = Field(default_factory=list, max_length=15)
    retain: int = Field(0, ge=0, le=30)
    min_amount: float = Field(0, ge=0, le=1e12)
    max_weight: float = Field(1, gt=0, le=1)

    @model_validator(mode="after")
    def check_budget(self):
        if self.require_full and self.max_weight * self.count < 1 - 1e-10:
            raise ValueError("满仓不可行，持有数量与证券上限不足")
        if self.weight == "manual" and not self.allocations:
            raise ValueError("指定权重模式需要逐证券配置 allocations")
        if any(
            not re.fullmatch(r"[0-9]{6}\.(SH|SZ)", k) or w < 0 for k, w in self.allocations.items()
        ):
            raise ValueError("证券分配格式无效")
        return self

    @field_validator("symbols")
    @classmethod
    def symbols_valid(cls, values):
        if any(not re.fullmatch(r"[0-9]{6}\.(SH|SZ)", s) for s in values):
            raise ValueError("只接受沪深证券，如 600000.SH")
        return sorted(set(values))


class EffectiveRate(Strict):
    start: date
    commission_bps: float | None = Field(None, ge=0, le=100)
    min_commission: float | None = Field(None, ge=0, le=1000)
    sell_tax_bps: float | None = Field(None, ge=0, le=100)
    transfer_bps: float | None = Field(None, ge=0, le=100)


class Costs(Strict):
    rates: list[EffectiveRate] = Field(default_factory=list, max_length=50)
    commission_bps: float = Field(2.5, ge=0, le=100)
    min_commission: float = Field(5, ge=0, le=1000)
    sell_tax_bps: float = Field(5, ge=0, le=100)
    transfer_bps: float = Field(0.1, ge=0, le=100)
    slippage_bps: float = Field(2, ge=0, le=100)
    impact_bps: float = Field(0, ge=0, le=100)
    participation: float = Field(0.02, gt=0, le=1)
    execution: Literal["open", "close", "vwap", "twap", "window_vwap", "limit"] = "open"
    limit_bps: float = Field(50, ge=-1000, le=1000)
    window_from: str = Field("09:35", pattern=r"^(09|1[0-5]):[0-5][0-9]$")
    window_to: str = Field("10:00", pattern=r"^(09|1[0-5]):[0-5][0-9]$")

    @model_validator(mode="after")
    def check_rates(self):
        if len({item.start for item in self.rates}) != len(self.rates):
            raise ValueError("同一生效日不得配置两项费率调整")
        return self

    def as_of(self, day):
        changes = {}
        for row in sorted(self.rates, key=lambda v: v.start):
            if row.start <= day:
                changes.update(row.model_dump(exclude={"start"}, exclude_none=True))
        return self.model_copy(update=changes) if changes else self

    def sensitivity_case(self, scale):
        keys = {
            "commission_bps",
            "slippage_bps",
            "impact_bps",
            "min_commission",
            "transfer_bps",
            "sell_tax_bps",
        }
        rates = [
            item.model_copy(
                update={
                    k: v * scale for k, v in item.model_dump(exclude_none=True).items() if k in keys
                }
            )
            for item in self.rates
        ]
        values = {k: v * scale for k, v in self.model_dump().items() if k in keys}
        return self.model_copy(update={**values, "rates": rates})


class View(Strict):
    kind: Literal["tilt", "annual_excess"] = "tilt"
    reference: str | None = Field(None, pattern="^[0-9a-f]{32}$")
    pool: Literal["stock", "equity", "bond", "gold"]
    start: date
    end: date
    expected: float = Field(ge=-1, le=1)
    confidence: float = Field(ge=0, le=1)
    note: str = Field("", max_length=400)

    @model_validator(mode="after")
    def coherent(self):
        if self.end < self.start:
            raise ValueError("观点失效日早于生效日")
        return self


class Training(Strict):
    seed: int = Field(17, ge=0, le=2**31 - 1)
    window: int = Field(0, ge=0, le=2510)
    max_samples: int = Field(400000, ge=500, le=1500000)
    l2: float = Field(5, ge=0.000001, le=1e5)
    rounds: int = Field(70, ge=5, le=450)
    rate: float = Field(0.07, gt=0, le=0.7)
    leaves: int = Field(15, ge=3, le=127)


class Tune(Strict):
    method: Literal["grid", "random", "tpe"] = "grid"
    trials: int = Field(6, ge=2, le=25)
    seconds: int = Field(240, ge=15, le=900)
    windows: list[int] = Field(default_factory=list, max_length=12)
    regularization: list[float] = Field(
        default_factory=lambda: [0.1, 1.0, 5.0, 20.0], max_length=10
    )

    @model_validator(mode="after")
    def ranges(self):
        if any(n < 2 or n > 252 for n in self.windows) or any(
            k < 1e-6 or k > 1e5 for k in self.regularization
        ):
            raise ValueError("候选窗口或正则化参数越界")
        return self


class Experiment(Strict):
    title: str = Field("动量研究", min_length=1, max_length=80)
    start: date
    end: date
    version: str | None = Field(None, pattern="^[0-9a-f]{64}$")
    pools: dict[str, Pool] = Field(default_factory=lambda: {"stock": Pool()})
    factors: list[Factor] = Field(default_factory=lambda: [Factor()], min_length=1, max_length=15)
    horizon: int = Field(5, ge=1, le=60)
    rebalance: int = Field(5, ge=1, le=252)
    capital: float = Field(1_000_000, ge=1000, le=1e11)
    benchmark: str = "000300.SH"
    costs: Costs = Field(default_factory=Costs)
    combine: Literal["manual", "equal", "rolling_ic", "rolling_ir", "optimal"] = "manual"
    ic_window: int = Field(60, ge=10, le=756)
    ic_min: int = Field(20, ge=5, le=756)
    full_report: bool = False
    clip_tail: float = Field(0.0, ge=0, le=0.15)
    orthogonal: bool = False
    neutralize: Literal["none", "size", "industry", "both"] = "none"
    tuning: Tune | None = None
    holdout_only: bool = False
    training: Training = Field(default_factory=Training)
    model: str = Field(
        "rank", pattern="^(rank|ridge|trees|logit|lightgbm|lambdarank|custom_[a-z][a-z0-9_]{0,39})$"
    )
    train_end: date | None = None
    validation_end: date | None = None
    refit_days: int = Field(0, ge=0, le=504)
    min_history: int = Field(20, ge=2, le=252)
    max_exposure: float = Field(1, gt=0, le=1)
    drawdown_stop: float | None = Field(None, gt=0, le=1)
    exclude_st: bool = True
    confirmed_etf_status: bool = False
    fund_signal: Literal["unit", "gross"] = "unit"
    valuation_knowledge: Literal["reconstructed", "observed"] = "reconstructed"
    views: list[View] = Field(default_factory=list, max_length=32)
    target_mode: Literal["fixed", "inverse_vol", "views", "posterior"] = "fixed"
    covariance: Literal["sample", "shrink", "ewma"] = "shrink"
    risk_window: int = Field(60, ge=10, le=252)
    vol_target: float | None = Field(None, gt=0, le=2)
    trade_band: float = Field(0, ge=0, le=0.5)
    period: Literal["sessions", "week", "month", "quarter"] = "sessions"
    sensitivity: bool = False

    @model_validator(mode="after")
    def coherent(self):
        if self.start >= self.end or (self.end - self.start).days > 5500:
            raise ValueError("无效研究区间")
        if self.benchmark not in INDICES:
            raise ValueError("基准未登记")
        if not self.pools or not self.pools.keys() <= set(POOLS):
            raise ValueError("资产池未登记")
        if not math.isclose(sum(p.budget for p in self.pools.values()), 1.0, abs_tol=1e-7):
            raise ValueError("股债金及股票预算之和必须为 100%")
        if self.holdout_only and not self.validation_end:
            raise ValueError("仅回放测试期时必须指定验证截止日")
        if self.tuning:
            if not self.train_end or not self.validation_end:
                raise ValueError("参数搜索必须划定独立的训练、验证和最终测试区间")
            if self.model == "rank" and not self.tuning.windows:
                raise ValueError("请提供因子候选窗口")
            if self.pools and any(p.factors for p in self.pools.values()):
                raise ValueError("自动搜索使用全局因子组，请先取消分池覆盖")
        if self.ic_min > self.ic_window:
            raise ValueError("可见样本门槛不得大于滚动估计窗口")
        if self.model != "rank" and self.combine != "manual":
            raise ValueError("机器学习使用原始特征排序，请关闭额外的动态合成")
        if self.neutralize != "none" and set(self.pools) != {"stock"}:
            raise ValueError("行业和市值中性化仅用于 A 股池")
        seen = set()
        for name, pool in self.pools.items():
            if pool.declared and (not pool.symbols or name == "stock"):
                raise ValueError("自定义 ETF 分类须填写对应资产池的固定代码，不能用于股票池")
            if pool.declared:
                # These ranges are LOF candidates in classification.sql, not ETF evidence.
                doubtful = [
                    s
                    for s in pool.symbols
                    if re.fullmatch(r"50[12][0-9]{3}[.]SH|16[0-9]{4}[.]SZ", s)
                ]
                if doubtful:
                    raise ValueError(
                        "固定 ETF 名单含 LOF 候选号段，须先核验产品身份：" + ", ".join(doubtful[:5])
                    )
            if seen.intersection(pool.symbols):
                raise ValueError("同一证券不能被指定到两个资产池")
            seen.update(pool.symbols)
        for fs in [self.factors, *[p.factors for p in self.pools.values() if p.factors]]:
            if not sum(abs(f.weight) for f in fs) or len(set(f.label for f in fs)) != len(fs):
                raise ValueError("因子重复或权重全部为零")
        if self.costs.window_from > self.costs.window_to:
            raise ValueError("执行时间窗口反向")
        if self.model != "rank" and not (self.train_end and self.validation_end):
            raise ValueError("训练与验证截止日必填")
        if self.train_end and not self.start <= self.train_end < self.end:
            raise ValueError("训练边界越界")
        if self.validation_end and (
            not self.train_end or not self.train_end < self.validation_end < self.end
        ):
            raise ValueError("验证边界越界")
        if any(p.weight == "market_cap" and k != "stock" for k, p in self.pools.items()):
            raise ValueError("只能在股票池使用市值加权")
        if self.target_mode in ("views", "posterior") and not self.views:
            raise ValueError("启用观点配置须有明确的研究观点")
        if self.target_mode == "posterior" and any(v.kind != "annual_excess" for v in self.views):
            raise ValueError("Black–Litterman 要求年化超额收益观点，不能混入仓位调整幅度")
        if self.target_mode == "views" and any(v.kind != "tilt" for v in self.views):
            raise ValueError("仓位调整模式仅接受相对幅度")
        if any(v.pool not in self.pools for v in self.views):
            raise ValueError("观点的资产池必须已启用")
        return self

    def params(self, **changes):
        return Experiment.model_validate({**self.model_dump(), **changes})
