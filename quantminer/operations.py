"""Validation only. Writer adapters do not ship in the public edition."""

from datetime import date
from pydantic import model_validator, Field
from quantminer.spec import Strict

REPAIRABLE = (
    "daily_bars",
    "trading_status",
    "fund_nav",
    "valuation_metrics",
    "index_constituents",
    "minute_bars",
    "minute_bars_5m",
    "corporate_actions",
    "share_structure",
    "financial_statement_items",
)


class Repair(Strict):
    dataset: str
    start: date
    end: date
    symbols: list[str] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def valid(self):
        from quantminer.universe import require_trading_scope
        from quantminer.data import canonical

        if (
            self.dataset not in REPAIRABLE
            or not date(2010, 1, 1) <= self.start <= self.end <= date.today()
            or (self.end - self.start).days > 31
        ):
            raise ValueError("定向补采仅允许已登记数据集，每次最多 32 个自然日")
        self.symbols = sorted(set(map(canonical, self.symbols)))
        require_trading_scope(self.symbols)
        if self.dataset not in ("index_constituents", "daily_bars") and not self.symbols:
            raise ValueError("该数据集须列出目标证券，禁止误触发全量同步")
        if self.dataset == "index_constituents" and self.symbols:
            raise ValueError("指数成分按日期补采")
        return self

    def command(self):
        raise RuntimeError("Public source has no production data writer.")


def plan(repair):
    raise ValueError("公开示例不提供外部数据源凭据。")


def update(job, progress):
    raise RuntimeError("公开示例不连接生产调度。")
