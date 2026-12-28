"""Cross-sectional scores and IC. Forward returns live only in evaluation/training."""

from datetime import date
from itertools import pairwise
import numpy as np
import polars as pl
from quantminer.spec import Experiment
from quantminer.panel import Panel
from quantminer.stock_identity import sort_scores

DAY = "trade_date"


def clean(x):
    return round(float(x), 12) if x is not None and np.isfinite(x) else None


def mean_std(values):
    a = np.asarray([v for v in values if v is not None and np.isfinite(v)], dtype=float)
    if len(a) == 0:
        return {"n": 0, "mean": None, "std": None, "positive": None, "ir": None}
    sd = np.std(a, ddof=1) if len(a) > 1 else 0
    return {
        "n": int(len(a)),
        "mean": float(a.mean()),
        "std": float(sd),
        "positive": float((a > 0).mean()),
        "ir": float(a.mean() / sd) if sd > 1e-12 else None,
    }


def summarize_ic(df):
    # Spearman ranks are computed after the pairwise null exclusion.
    pairs = df.select(DAY, "score", "forward").filter(
        pl.col("forward").is_finite() & pl.col("score").is_finite()
    )
    if pairs.is_empty():
        return {"ic": mean_std([]), "rank_ic": mean_std([]), "daily": [], "groups": []}
    pairs = pairs.with_columns(
        pl.col("score").rank().over(DAY).alias("_rank"),
        pl.col("forward").rank().over(DAY).alias("_target"),
        pl.len().over(DAY).alias("_n"),
    )
    rows = (
        pairs.group_by(DAY)
        .agg(
            pl.len().alias("n"),
            pl.corr("score", "forward").alias("ic"),
            pl.corr("_rank", "_target").alias("rank_ic"),
        )
        .sort(DAY)
    )
    daily = [
        {
            "date": str(d),
            "n": n,
            "ic": clean(ic) if n >= 3 else None,
            "rank_ic": clean(ric) if n >= 3 else None,
        }
        for d, n, ic, ric in rows.iter_rows()
    ]
    groups = (
        pairs.with_columns((((pl.col("_rank") - 1) * 5 / pl.col("_n")).floor() + 1).alias("group"))
        .group_by(DAY, "group")
        .agg(pl.col("forward").mean())
        .group_by("group")
        .agg(pl.col("forward").mean().round(12).alias("return"), pl.len().alias("days"))
        .sort("group")
        .to_dicts()
    )
    return {
        "ic": mean_std(r["ic"] for r in daily),
        "rank_ic": mean_std(r["rank_ic"] for r in daily),
        "daily": daily,
        "groups": groups,
    }


def rank_observations(data, keys):
    """Only compute Spearman for per-feature monitors and horizon decay.

    Re-rank after pairwise deletion, even if a security is in the trading
    universe. Forward returns can be invalid on different dates per symbol.
    """
    if len(keys) > 1 and not all(
        data[k].is_finite().all() and not data[k].null_count() for k in keys
    ):
        return {k: rank_observations(data, [k])[k] for k in keys}
    active = pl.col("forward").is_finite()
    if len(keys) == 1:
        active = active & pl.col(keys[0]).is_finite()
    pairs = data.select(DAY, "forward", *keys).filter(active)
    if pairs.is_empty():
        return {k: {"daily": [], "rank_ic": mean_std([])} for k in keys}
    # Demeaning and scaling use the same Polars correlation kernel as the
    # full report. No portfolio quintiles or Pearson values are needed here.
    phases = (
        pairs.group_by(DAY)
        .agg(
            pl.len().alias("n"), *[pl.corr(k, "forward", method="spearman").alias(k) for k in keys]
        )
        .sort(DAY)
    )
    out = {}
    for k in keys:
        rows = [
            {"date": str(d), "rank_ic": clean(v) if n >= 3 else None}
            for d, n, v in phases.select(DAY, "n", k).iter_rows()
        ]
        out[k] = {"daily": rows, "rank_ic": mean_std(r["rank_ic"] for r in rows)}
    return out


class ForwardPrices:
    """A symbol × session address space. An absent exit never moves to the next print."""

    def __init__(self, all_rows, days):
        if any(a >= b for a, b in pairwise(days)):
            raise ValueError("收益标签需要严格递增且不重复的交易日历")
        self.sessions = pl.Series("exit", days, dtype=pl.Date)
        self.width = len(days)
        codes = all_rows["symbol"].unique().sort()
        self.symbols = pl.Enum(codes)
        size = self.width * len(codes)
        if not days or size > 42_000_000:
            raise ValueError("收益标签空间超出单任务预算，请分段研究")
        # Encode the exact trading calendar once, including exchange holidays.
        keys = self.sessions.cast(pl.Int32).to_numpy()
        self.start = int(keys[0])
        self.address = np.full(int(keys[-1]) - self.start + 1, -1, dtype=np.int32)
        self.address[keys - self.start] = np.arange(self.width, dtype=np.int32)
        self.prices = np.full(size, np.nan, dtype=np.float64)
        for block in all_rows.select(DAY, "symbol", "adj_close", "volume").iter_slices(500000):
            slot = self.position(block)
            px = (
                block.select(pl.when(pl.col("volume") > 0).then(pl.col("adj_close")))
                .to_series()
                .to_numpy()
            )
            self.prices[slot] = px

    def position(self, rows):
        when = rows[DAY].cast(pl.Int32).to_numpy() - self.start
        if when.size and (when.min() < 0 or when.max() >= len(self.address)):
            raise ValueError("收益标签日期越界")
        offset = self.address[when]
        if (offset < 0).any():
            raise ValueError("行情日期不在交易日历中")
        code = rows["symbol"].cast(self.symbols).to_physical().to_numpy().astype(np.int32)
        return code * self.width + offset

    def locate(self, rows):
        return rows.with_columns(pl.Series("__price_slot", self.position(rows)))

    def attach(self, rows, horizon):
        # Index labels strictly outside the current row. Blends and estimators
        # may use the result only after its explicit exit date has been reached.
        if type(horizon) is not int or horizon < 1:
            raise ValueError("标签持有期必须为正整数")
        if horizon >= self.width:
            return rows.with_columns(
                pl.lit(None, dtype=pl.Date).alias("exit"),
                pl.lit(None, dtype=pl.Float64).alias("forward"),
            )
        slots = rows["__price_slot"].to_numpy()
        column = slots % self.width + horizon
        cut = column >= self.width
        idx = slots + horizon
        idx[cut] = 0
        prices = self.prices[idx]
        prices[cut] = np.nan
        dates = self.sessions.extend_constant(None, 1).gather(
            pl.Series(np.minimum(column, self.width))
        )
        return rows.with_columns(
            dates,
            (pl.Series("_f", prices, nan_to_null=True) / pl.col("adj_close") - 1).alias("forward"),
        )


def attach_label(rows, all_rows, days, horizon):
    """Standalone interface for small tests and external Python experiments."""
    grid = ForwardPrices(all_rows, days)
    return grid.attach(grid.locate(rows), horizon).drop("__price_slot")


def matrix(panel, spec, group, pool, diagnostics, grid=None):
    from quantminer import blend

    all_rows = panel.frame
    fs = pool.factors or spec.factors
    keys = [f.label for f in fs]
    columns = [DAY, "symbol", "adj_close", "volatility", *keys]
    if spec.neutralize in ("size", "both"):
        columns.append("total_mv")
    if spec.neutralize in ("industry", "both"):
        columns.append("sector")
    # Project before the row gather. OHLC, status, metadata and factors of
    # other pools are not inputs to this cross-section.
    eligible = (
        (pl.col("pool") == group)
        & pl.col("eligible")
        & (pl.col("age") >= spec.min_history)
        & (pl.col("amount").fill_null(0) >= pool.min_amount)
    )
    subset = all_rows.lazy().filter(eligible).select(columns).collect()
    valid = subset.filter(pl.all_horizontal([pl.col(k).is_finite() for k in keys]))
    subset = subset.select(DAY, *keys)
    valid = blend.preprocess(valid, keys, spec)
    if valid.is_empty():
        raise ValueError(f"{group} 无可用值，请核对实际可见日期、报告覆盖、预热窗口和中性化分组")
    names = ["rank_" + k for k in keys]
    valid = valid.select(DAY, "symbol", "adj_close", "volatility", *keys).with_columns(
        [
            ((pl.col(k).rank().over(DAY) - 0.5) / pl.len().over(DAY)).alias(r)
            for k, r in zip(keys, names, strict=True)
        ]
    )
    data = valid
    if diagnostics or spec.model != "rank" or spec.combine in blend.DYNAMIC:
        grid = grid or ForwardPrices(all_rows, panel.days)
        data = grid.attach(grid.locate(valid), spec.horizon)
    return fs, keys, names, subset, valid.select(DAY), data


def evaluate(panel: Panel, spec: Experiment, *, diagnostics=True):
    from quantminer import blend

    all_rows = panel.frame
    grid = ForwardPrices(all_rows, panel.days) if diagnostics else None
    outputs = {}
    scores = {}
    for group, pool in spec.pools.items():
        if not pool.budget:
            continue
        fs, keys, names, subset, valid, data = matrix(panel, spec, group, pool, diagnostics, grid)
        model = blend_log = None
        if spec.model == "rank":
            data, blend_log = blend.merge(data, fs, names, spec)
        else:
            from quantminer.training import learn

            data, model = learn(data, names, spec, panel.days, record=diagnostics)
        if spec.holdout_only or spec.model != "rank":
            data = data.filter(pl.col(DAY) > spec.validation_end)
            # The sample coverage denominator must also refer to the untouched test set.
            subset = subset.filter(pl.col(DAY) > spec.validation_end)
            valid = valid.filter(pl.col(DAY) > spec.validation_end)
            if data.is_empty():
                raise ValueError(f"{group} 未获得验证期之后的有效信号")
        labels = getattr(panel, "counts", {}).get("code_changes", []) if group == "stock" else []
        if not diagnostics:
            scores[group] = sort_scores(data.select(DAY, "symbol", "score", "volatility"), labels)
            continue
        # Release large columns before ranking repeated horizons.
        denominator = subset.height
        valid_rows = valid.height
        coverage = {col: subset[col].is_finite().sum() / max(1, denominator) for col in keys}
        del valid, subset
        # Never use label availability to decide which securities are tradable.
        assessment = summarize_ic(data)
        assessment.update(
            {
                "model": model,
                "blend": blend_log,
                "rows": data.height,
                "excluded": denominator - valid_rows,
                "factor_keys": keys,
                "factor_ic": {},
                "correlation": {},
                "decay": {},
                "coverage": valid_rows / max(1, denominator),
            }
        )
        from quantminer import observations

        timeline = observations.schedule(panel.days, spec)
        observed = []
        statistics = rank_observations(data, keys)
        for f, n in zip(fs, names, strict=True):
            part = statistics[f.label]
            direction = (
                0
                if spec.model != "rank" or spec.combine in blend.DYNAMIC
                else (f.weight > 0) - (f.weight < 0)
            )
            observed.append(observations.observe(timeline, part["daily"], direction, name=f.label))
            assessment["factor_ic"][f.label] = {**part["rank_ic"], "coverage": coverage[f.label]}
            assessment["correlation"][f.label] = {
                k: clean(data.select(pl.corr(n, col)).item())
                for k, col in zip(keys, names, strict=True)
            }
        assessment["monitor"] = observations.summarize(timeline, assessment["daily"], observed)
        for h in sorted({1, 5, 10, 20, spec.horizon}):
            if h == spec.horizon:
                assessment["decay"][str(h)] = assessment["rank_ic"]["mean"]
            elif len(panel.days) > h:
                pairs = grid.attach(data.select(DAY, "__price_slot", "adj_close", "score"), h)
                assessment["decay"][str(h)] = rank_observations(pairs, ["score"])["score"][
                    "rank_ic"
                ]["mean"]
        if spec.train_end and spec.model == "rank" and not spec.holdout_only:
            assessment["split"] = {
                "in": rank_observations(
                    data.select(DAY, "forward", "score", "exit").filter(
                        pl.col("exit") <= spec.train_end
                    ),
                    ["score"],
                )["score"]["rank_ic"],
                "out": rank_observations(
                    data.select(DAY, "forward", "score").filter(
                        pl.col(DAY) > (spec.validation_end or spec.train_end)
                    ),
                    ["score"],
                )["score"]["rank_ic"],
            }
        if spec.full_report:
            from quantminer.diagnostics import extended

            assessment["diagnostics"] = extended(
                data, keys, names, assessment, panel.benchmark[spec.benchmark]
            )
        if blend_log and not any(not r["fallback"] for r in blend_log["days"]):
            panel.notes.append(f"{group} 在整个区间缺少稳定到期 IC，本次都使用手工权重。")
        if assessment["rank_ic"]["n"] < 20:
            panel.notes.append(f"{group} 的有效 Rank IC 日期少于 20 天，只作流程验证。")
        latest = sort_scores(
            data.filter(pl.col(DAY) == pl.col(DAY).max()).select(DAY, "symbol", "score", *keys),
            labels,
        )
        ordered = sort_scores(data.select(DAY, "symbol", "score", "volatility"), labels)
        del data
        assessment["latest"] = latest.select("symbol", "score", *keys).head(100).to_dicts()
        assessment["latest_date"] = str(ordered[DAY].max())
        outputs[group] = assessment
        scores[group] = ordered.select(DAY, "symbol", "score", "volatility")
    return outputs, scores


def cross_section(scores, day: date):
    return {group: frame.filter(pl.col(DAY) == day) for group, frame in scores.items()}
