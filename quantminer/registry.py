"""User-maintained research templates, trials, and observation records."""

from decimal import Decimal
from typing import Literal
from pydantic import Field, model_validator
from quantminer import model_board, store
from quantminer.spec import Experiment, Strict, View, Factor, INDICES
from quantminer.factors import requested, REGISTRY
from quantminer.versions import reader, manifest


class Strategy(Strict):
    title: str = Field(min_length=1, max_length=80)
    spec: Experiment
    notes: str = Field("", max_length=1800)
    tags: list[str] = Field(default_factory=list, max_length=16)
    status: Literal["draft", "testing", "paper", "retired"] = "draft"

    @model_validator(mode="after")
    def known(self):
        requested(self.spec)
        return self


class Watch(Strict):
    title: str = Field(min_length=1, max_length=80)
    symbols: list[str] = Field(max_length=500)

    @model_validator(mode="after")
    def normal(self):
        from quantminer.spec import Pool

        self.symbols = Pool(symbols=self.symbols).symbols
        return self


class Filter(Strict):
    ic: float = Field(0, ge=0, le=1)
    ir: float = Field(0, ge=0, le=1e6)
    coverage: float = Field(0, ge=0, le=1)
    days: int = Field(0, ge=0, le=5000)
    max_vif: float | None = Field(None, ge=1, le=1e6)
    max_corr: float = Field(1, ge=0, le=1)


class Notebook(Strict):
    title: str = Field(min_length=1, max_length=80)
    factors: list[Factor] = Field(min_length=1, max_length=15)
    category: str = Field("个人组合", min_length=1, max_length=60)
    tags: list[str] = Field(default_factory=list, max_length=16)
    criteria: Filter | None = None
    source: str | None = Field(None, pattern="^[a-f0-9]{32}$")
    notes: str = Field("", max_length=1800)
    related: list[str] = Field(default_factory=list, max_length=24)

    @model_validator(mode="after")
    def known(self):
        if any(f.name not in REGISTRY for f in self.factors):
            raise ValueError("组合中包含未登记的 Python 因子")
        if len({f.label for f in self.factors}) != len(self.factors) or not any(
            f.weight for f in self.factors
        ):
            raise ValueError("因子组合重复或权重全部为零")
        return self


class Prediction(Strict):
    title: str = Field(min_length=1, max_length=80)
    thesis: str = Field(min_length=1, max_length=2400)
    benchmark: str = "000300.SH"
    probability: float = Field(ge=0, le=1)
    threshold: float = Field(ge=-1, le=2, default=0)
    view: View
    references: list[str] = Field(default_factory=list, max_length=24)

    @model_validator(mode="after")
    def known(self):
        if self.benchmark not in INDICES or self.view.start >= self.view.end:
            raise ValueError("观点需要有效基准与起止日期")
        return self


class Review(Strict):
    title: str = Field(min_length=1, max_length=80)
    experiment: str = Field(pattern="^[0-9a-f]{32}$")
    hypothesis: str = Field("", max_length=2000)
    findings: str = Field(min_length=1, max_length=5000)
    decision: Literal["keep", "revise", "reject", "observe"] = "observe"
    related: list[str] = Field(default_factory=list, max_length=25)


TYPES = {
    "strategy": Strategy,
    "watch": Watch,
    "view": Prediction,
    "recipe": Notebook,
    "review": Review,
    model_board.KIND: model_board.Decision,
}


def registered_views(spec):
    """Only compare immutable input fields. Zero confidence explicitly opts out."""
    if spec.target_mode not in ("views", "posterior"):
        return
    seen = set()
    for view in spec.views:
        ref = view.reference
        if not ref:
            continue
        if ref in seen:
            raise ValueError("同一登记观点不能重复影响一项策略")
        seen.add(ref)
        try:
            record = store.fetch("view", ref)
        except KeyError:
            raise ValueError("关联的登记观点不存在") from None
        recorded = Prediction.model_validate(record["body"]).view
        # Display labels can vary. The reference must never be reused for a new thesis.
        if any(
            getattr(view, k) != getattr(recorded, k)
            for k in ("pool", "kind", "start", "end", "expected")
        ) or view.confidence not in (0, recorded.confidence):
            raise ValueError("关联观点与登记内容不同，请选择原始记录或另建情景")


def write(kind, body, ident=None, rev=None):
    if kind not in TYPES:
        raise ValueError("不支持的记录类别")
    if kind == "view" and ident:
        raise ValueError("已登记的预测不可改写，请新增一条观点")
    model = TYPES[kind].model_validate(body)
    if kind == model_board.KIND:
        if ident is not None or rev is not None:
            raise ValueError("模型基线决定只可追加")
        return model_board.record(model)
    if kind == "strategy":
        registered_views(model.spec)
    if kind == "review":
        store.lookup(model.experiment)
    return store.save(kind, ident, model.model_dump(mode="json"), rev)


def _observations(version, predictions):
    """One calendar read and one quote read, even for overlapping forecasts."""
    from bisect import bisect_left, bisect_right

    if not predictions:
        return {}
    first = min(p.view.start for p in predictions)
    last = max(p.view.end for p in predictions)
    with reader(version=version, tables=["index_bars", "trading_calendar"]) as db:
        sessions = [
            t[0]
            for t in db.execute(
                """select distinct trade_date from trading_calendar
            where is_trading and trade_date between ? and ? order by trade_date""",
                [first, last],
            ).fetchall()
        ]
        pairs = {}
        for p in predictions:
            left = bisect_left(sessions, p.view.start)
            right = bisect_right(sessions, p.view.end)
            if right - left >= 2:
                key = (p.benchmark, p.view.start, p.view.end)
                pairs[key] = (sessions[left], sessions[right - 1])
        if not pairs:
            return {}
        indices = sorted({k[0] for k in pairs})
        dates = sorted({d for pair in pairs.values() for d in pair})
        prices = {
            (b, d): v
            for b, d, v in db.execute(
                """select symbol,trade_date,min(close)
            from index_bars where frequency='1d' and symbol in (select unnest(?))
            and trade_date in (select unnest(?)) and trade_date between ? and ?
            group by symbol,trade_date having count(*)=1 and min(close)>0 and isfinite(min(close))""",
                [indices, dates, dates[0], dates[-1]],
            ).fetchall()
        }
    return {
        k: ((a, b), prices[k[0], a], prices[k[0], b])
        for k, (a, b) in pairs.items()
        if (k[0], a) in prices and (k[0], b) in prices
    }


def outcomes():
    """Premises pre-registered before the start date only count in the live score."""
    from quantminer.runtime import SH

    rows = store.records("view")
    if not rows:
        return {"data": [], "scored": 0, "brier": None}
    snapshot = manifest()
    version = snapshot.get("version")
    day = snapshot["content"]["as_of"]
    latest = {}
    ready = []
    for r in rows:
        p = Prediction.model_validate(r["body"])
        r["prospective"] = r["created"].astimezone(SH).date() < p.view.start
        r["outcome"] = None
        r["counted"] = False
        r["score_status"] = "pending"
        if str(p.view.end) <= day:
            r["score_status"] = "missing"
            ready.append((r, p))
    observations = _observations(version, [p for _, p in ready])
    for r, p in ready:
        observed = observations.get((p.benchmark, p.view.start, p.view.end))
        if observed is None:
            continue
        pair, close_start, close_end = observed
        eligible = r["prospective"]
        # Equality at a decimal threshold does not count as an exceedance.
        realized = Decimal(str(close_end)) / Decimal(str(close_start)) - 1
        event = realized > Decimal(str(p.threshold))
        ret = float(realized)
        brier = (p.probability - int(event)) ** 2
        r["outcome"] = {
            "start": pair[0],
            "end": pair[1],
            "return": ret,
            "event": event,
            "brier": brier,
        }
        r["score_status"] = "superseded" if eligible else "backfill"
        if eligible:
            # One binary event per benchmark, realized sessions and threshold.
            # Different titles or target pools do not create independent trials.
            key = (p.benchmark, *pair, p.threshold)
            previous = latest.get(key)
            if previous is None or (r["created"], r.get("id", "")) > (
                previous["created"],
                previous.get("id", ""),
            ):
                latest[key] = r
    scores = []
    for row in latest.values():
        row["counted"] = True
        row["score_status"] = "scored"
        scores.append(row["outcome"]["brier"])
    return {
        "data": rows,
        "scored": len(scores),
        "brier": sum(scores) / len(scores) if scores else None,
        "version": version,
        "as_of": day,
    }
