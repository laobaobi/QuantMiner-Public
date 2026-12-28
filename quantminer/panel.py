"""Point-in-time candidate panel, distinct from the raw bars used for execution."""

from dataclasses import dataclass
from datetime import date, timedelta
import polars as pl

from quantminer import classification, materialize, stock_identity
from quantminer.spec import Experiment
from quantminer.factors import calculate, requested, columns
from quantminer.versions import reader, manifest


@dataclass
class Panel:
    frame: pl.DataFrame
    days: list[date]
    benchmark: dict[str, dict[date, float]]
    notes: list[str]
    counts: dict
    version: str
    history: pl.DataFrame | None = None


def calendar(db, spec, warmup, min_sessions=2):
    dates = [
        row[0]
        for row in db.execute(
            "select trade_date from trading_calendar where is_trading and trade_date<=? order by 1",
            [spec.end],
        ).fetchall()
    ]
    days = [day for day in dates if day >= spec.start]
    prev = [day for day in dates if day < spec.start]
    if len(days) < min_sessions:
        raise ValueError("至少需要两个交易日")
    if len(prev) < warmup:
        raise ValueError(f"研究开始前需预留 {warmup} 个交易日，当前只有 {len(prev)} 个")
    return days, prev[-warmup], prev[-1]


def requires_etf_directory(spec, doc):
    active = [p for k, p in spec.pools.items() if k != "stock" and p.budget]
    return bool(active) and (
        "etf_profiles" in doc["content"].get("sql", {}) or any(not p.declared for p in active)
    )


def fund_groups(db, spec, days, *, notes=None):
    """Check declared ETF samples only against the directory already visible that day."""
    funds = {k for k, p in spec.pools.items() if k != "stock" and p.budget}
    if not funds:
        return None
    fixed = {symbol: k for k in funds if spec.pools[k].declared for symbol in spec.pools[k].symbols}
    dynamic = {k for k in funds if not spec.pools[k].declared}
    provisional = []
    expired = 0
    dates = db.execute(
        """select as_of_date,max(timezone('Asia/Shanghai',fetched_at)::date) as observed
        from etf_profiles where as_of_date<=? group by 1 having count(fetched_at)=count(*) order by 1""",
        [days[-1]],
    ).fetchall()
    snapshots = {}
    seen = {}
    for day in days:
        available = [d for d, obs in dates if d <= day and obs <= day]
        if not available or day - max(available) > timedelta(days=7):
            if not dynamic:
                if not available:
                    provisional.append(day)
                else:
                    expired += 1
                continue
            first = min(
                (
                    max(d, obs)
                    for d, obs in dates
                    if obs <= d + timedelta(days=7) and obs <= days[-1]
                ),
                default="未知",
            )
            raise ValueError(
                f"{day} 缺少当时已知的 ETF 分类，禁止用后来分类回填。区间截止前首个完整目录可见日 {first}"
            )
        stamp = max(available)
        if stamp not in snapshots:
            # profile date is resolved separately from observation date.
            # A frozen ETF panel must not depend on an external LOF directory.
            rows = classification.snapshot(db, stamp, observed=False, with_lof=False)
            selected = rows.filter((pl.col("kind") == "etf") & pl.col("asset").is_in(sorted(funds)))
            if fixed:
                intended = pl.col("symbol").replace_strict(
                    fixed, default=None, return_dtype=pl.String
                )
                selected = selected.filter(
                    (intended.is_null() & pl.col("asset").is_in(sorted(dynamic)))
                    | (intended == pl.col("asset"))
                )
            snapshots[stamp] = selected
        seen[day] = (
            snapshots[stamp]
            .filter(pl.col("list_date") <= day)
            .select("symbol", pl.col("asset").alias("fund_group"), pl.lit(day).alias("trade_date"))
        )
    parts = list(seen.values())
    if provisional:
        assumed = pl.DataFrame({"symbol": list(fixed), "fund_group": list(fixed.values())})
        parts.append(assumed.join(pl.DataFrame({"trade_date": provisional}), how="cross"))
        if notes is not None:
            notes.append(
                f"完整 ETF 目录首次可见前有 {len(provisional)} 个交易日仅按固定名单假设分池，未用后来目录回填。"
            )
    if expired and notes is not None:
        notes.append(f"已有 ETF 目录超出 7 天有效期，暂停 {expired} 个交易日的固定 ETF 入选。")
    if not parts:
        return pl.DataFrame(
            schema={"symbol": pl.String, "fund_group": pl.String, "trade_date": pl.Date}
        )
    return pl.concat(parts)


def valuation_projection(fields, knowledge):
    """Only the four registered valuation fields can be projected into a factor panel."""
    from quantminer.features import VALUE

    if not set(fields) <= VALUE or knowledge not in ("reconstructed", "observed"):
        raise ValueError("估值字段或时点口径无效")
    if knowledge == "reconstructed":
        return ",".join("v." + field for field in fields)
    seen = """timezone('Asia/Shanghai',v.fetched_at)::date=v.trade_date
            and (v.shares_as_of is null or v.shares_as_of<=v.trade_date)"""
    out = []
    for field in fields:
        basis = (
            f" and v.{field}_basis='vendor_reported'" if field in {"float_mv", "total_mv"} else ""
        )
        out.append(f"case when {seen}{basis} then v.{field} end as {field}")
    return ",".join(out)


def load_panel(spec: Experiment, *, min_sessions=2) -> Panel:
    doc = manifest(spec.version)
    version = doc["version"]
    latest = date.fromisoformat(doc["content"]["as_of"])
    if spec.end > latest:
        raise ValueError(f"版本截至 {latest}，请缩短区间或刷新研究版本")
    from quantminer import features

    inputs = features.inputs(spec, columns(spec))
    val = sorted(inputs & features.VALUE)
    tables = {"daily_bars", "adj_factors", "trading_status", "trading_calendar", "index_bars"}
    tables.update(features.dependencies(inputs))
    gross = spec.fund_signal == "gross" and any(
        k != "stock" and p.budget for k, p in spec.pools.items()
    )
    if gross:
        if "corporate_actions" not in doc["content"]["sql"]:
            raise ValueError("研究版缺少基金权益事件，无法生成含息信号")
        from quantminer import fund_returns

        tables.add("corporate_actions")
    if requires_etf_directory(spec, doc):
        tables.update(["industry_members", "etf_profiles"])
    notes = [
        "历史行情采用冻结版本的收盘后重建口径，原始价成交，后复权信号。指数为价格指数，不含分红再投资。"
    ]
    if val:
        if spec.valuation_knowledge == "observed":
            notes.append(
                "估值仅用上海交易日当天采集的记录，市值另限供应商直接报告。缺值不前填，行情与复权仍为版本重建。"
            )
        else:
            notes.append(
                "估值按交易日重建，可能包含后续披露的股本及修订，不代表当时已知。缺值不前填，部分退市证券无估值。"
            )
    if any(p.symbols for p in spec.pools.values()):
        notes.append("含指定证券名单，仅验证指定样本，不代表全市场表现。")
    warm = features.lookback(spec)
    from quantminer.partitions import Window

    with reader(version, ["trading_calendar"]) as db:
        days, first, anchor = calendar(db, spec, warm, min_sessions)
    active_pools = [p for p in spec.pools.values() if p.budget]
    fixed = (
        tuple(sorted(s for p in active_pools for s in p.symbols))
        if all(p.symbols for p in active_pools)
        else ()
    )
    transitions = stock_identity.candidates(spec.pools.get("stock"), first, latest)
    # Fixed requests must also validate the predecessor's raw prices.
    scan = tuple(sorted(set(fixed) | {e.predecessor for e in transitions})) if fixed else ()
    window = Window(first, spec.end, scan if len(scan) <= 120 else ())
    with reader(version, tables, window=window) as db:
        identities = stock_identity.check_twins(db, transitions, first, spec.end)
        if identities:
            overlaps = sum(r["overlap"] for r in identities)
            notes.append(
                f"核验 {len(identities)} 组一对一换码，去除 {overlaps} 条重叠成交日记录（含预热期）。"
                + "按通达信连续代码选股和记账，不叠加两源成交量。成交明细另列当日代码。"
            )
        funds = fund_groups(db, spec, days, notes=notes) if "etf_profiles" in tables else None
        if funds is not None:
            notes.append("ETF 从完整目录可见后按日核对，缺日沿用不超过 7 个自然日的最近目录。")
        symbols = []
        declared = {}
        for name, p in spec.pools.items():
            if not p.budget:
                continue
            if name == "stock":
                universe = [
                    r[0]
                    for r in db.execute(
                        """select symbol from instruments where asset_type='stock' and
                           right(symbol,3) in ('.SH','.SZ') and list_date<=? and (delist_date is null or delist_date>=?)""",
                        [spec.end, spec.start],
                    ).fetchall()
                ]
                universe = stock_identity.single_series(universe, identities, transitions)
            elif p.declared:
                # Classification supplied by the researcher. Do not infer a past pool from a future directory.
                universe = [
                    r[0]
                    for r in db.execute(
                        """select symbol from instruments where asset_type='etf'
                     and list_date<=? and (delist_date is null or delist_date>=?)""",
                        [spec.end, spec.start],
                    ).fetchall()
                ]
                declared.update({s: name for s in p.symbols})
            else:
                universe = funds.filter(pl.col("fund_group") == name)["symbol"].unique().to_list()
            if p.symbols:
                absent = set(p.symbols) - set(universe)
                if absent:
                    raise ValueError(
                        f"证券未在所选期间的 {name} 池内 " + ", ".join(sorted(absent)[:8])
                    )
                universe = p.symbols
            if not universe:
                raise ValueError(f"{name} 资产池没有可用证券")
            symbols.extend(universe)
        db.execute("create temp table scope as select distinct unnest(?) as symbol", [symbols])
        sql = """with b as (select symbol,trade_date,open,high,low,close,volume,amount,pre_close
            from daily_bars semi join scope using(symbol) where trade_date between $first and $last),
            a as (select symbol,trade_date,factor from adj_factors semi join scope using(symbol)
             where trade_date between $first and $last and adjust_type='hfq'),
            s as (select symbol,trade_date,risk_warning,status,is_trading from trading_status semi join scope using(symbol)
             where trade_date between $first and $last)
            select b.*,a.factor,b.close*a.factor as adj_close,s.status,s.is_trading,s.risk_warning,
            i.list_date,i.delist_date,i.asset_type"""
        if val:
            sql += "," + valuation_projection(val, spec.valuation_knowledge)
        sql += """ from b join instruments i using(symbol) left join a using(symbol,trade_date)
            left join s using(symbol,trade_date) """
        if val:
            sql += " left join valuation_metrics v using(symbol,trade_date)"
        bars = db.sql(sql, params={"first": first, "last": spec.end}).pl()
        bars = features.enrich(db, bars, inputs, first, spec.end, notes)
        if gross:
            actions = fund_returns.terms(db, first, spec.end)
        indices = {}
        for sym, d, price in db.execute(
            "select symbol,trade_date,close from index_bars where frequency='1d' and trade_date between ? and ?",
            [min(anchor, days[0] - timedelta(days=60)), spec.end],
        ).fetchall():
            if price and price > 0:
                indices.setdefault(sym, {})[d] = price
        if set(days + [anchor]) - indices.get(spec.benchmark, {}).keys():
            raise ValueError("所选基准在研究期缺行情，禁止自动填充")
    if bars.is_empty() or bars.select("symbol", "trade_date").is_duplicated().any():
        raise ValueError("无行情或行情、复权、状态关联键重复")
    traded = pl.col("volume") > 0
    invalid = bars.filter(
        traded
        & (
            (pl.col("low") <= 0)
            | (pl.col("low") > pl.min_horizontal("close", "open"))
            | (pl.col("high") < pl.max_horizontal("open", "close"))
            | ~pl.all_horizontal([pl.col(x).is_finite() for x in ["close", "open", "low", "high"]])
        ).fill_null(True)
    )
    if invalid.height:
        raise ValueError(f"{invalid.height} 条无效量价，首个异常 {invalid['symbol'][0]}")
    missing = bars.filter(
        traded & (~pl.col("adj_close").is_finite() | (pl.col("adj_close") <= 0)).fill_null(True)
    )
    if missing.height:
        raise ValueError(f"缺有效后复权因子 {missing.height} 条，例如 {missing['symbol'][0]}")
    if gross:
        bars, distributions = fund_returns.gross_prices(bars, actions, days[0])
    if funds is not None:
        bars = bars.join(funds, on=["symbol", "trade_date"], how="left", validate="m:1")
    else:
        bars = bars.with_columns(pl.lit(None, dtype=pl.String).alias("fund_group"))
    if declared:
        notes.append("自定义 ETF 固定样本可能有幸存者与事后选择偏差，仅作样本研究。")
        if funds is None:
            notes.append("该版本无 ETF 目录，固定分池完全来自用户声明，未核实历史身份。")
            bars = bars.with_columns(
                pl.col("symbol")
                .replace_strict(declared, default=pl.col("fund_group"))
                .alias("fund_group")
            )
        else:
            excluded = bars.select("symbol", "trade_date", "volume", "fund_group").filter(
                pl.col("symbol").is_in(sorted(declared))
                & (pl.col("trade_date") >= days[0])
                & (pl.col("volume") > 0)
                & pl.col("fund_group").is_null()
            )
            if excluded.height:
                examples = ", ".join(excluded["symbol"].unique().sort().head(5).to_list())
                notes.append(
                    f"固定 ETF 与目录分池冲突、身份待核或目录失效，{excluded.height} 条成交日记录未进入候选池。涉及 {examples}。"
                )
    bars = bars.with_columns(
        pl.when(pl.col("asset_type") == "stock")
        .then(pl.lit("stock"))
        .otherwise(pl.col("fund_group"))
        .alias("pool")
    )
    # Prevent crossing future listing boundaries; no current-status filtering of historical rows.
    active = (pl.col("list_date") <= pl.col("trade_date")) & (
        (pl.col("delist_date") > pl.col("trade_date")) | pl.col("delist_date").is_null()
    )
    normal = (pl.col("status") == "normal") & pl.col("is_trading")
    if spec.exclude_st:
        normal = normal & pl.col("risk_warning").eq(False)
    fund_ok = (pl.col("status") == "normal") & pl.col("is_trading")
    if not spec.confirmed_etf_status:
        # A traded bar only provides indirect evidence. Explicit non-trading
        # or non-normal status always wins, even in permissive research mode.
        fund_ok = (pl.col("status").is_null() | (pl.col("status") == "normal")) & (
            pl.col("is_trading").is_null() | pl.col("is_trading")
        )
    eligible = (
        active
        & traded
        & pl.col("pool").is_not_null()
        & pl.when(pl.col("pool") == "stock").then(normal).otherwise(fund_ok)
    )
    bars = bars.with_columns(eligible.fill_null(False).alias("eligible"))
    if bars.height > 7_000_000 and len(requested(spec)) > 6:
        raise ValueError("大样本请分组计算，每批最多六个因子")
    identity = materialize.scope(doc, first, spec.end, symbols, inputs, gross_funds=gross)
    if val and spec.valuation_knowledge == "observed":
        from quantminer.runtime import digest

        identity = digest([identity, "observed-valuation-v1"])
        sample = bars.select("eligible", "trade_date", *val).filter(
            (pl.col("trade_date") >= days[0]) & pl.col("eligible")
        )
        for field in val:
            count = sample[field].count()
            if not count:
                raise ValueError(f"候选池缺少当日已采的估值字段 {field}。请核对日期与来源。")
            notes.append(f"候选池当日已采估值 {field} 非空 {count}/{sample.height} 条。")
    derived = calculate(bars, spec, identity)
    history = None
    if features.risk_needed(spec):
        history = derived.select(
            "trade_date",
            "symbol",
            pl.when((pl.col("volume") > 0) & pl.col("ret").is_finite())
            .then(pl.col("ret"))
            .alias("ret"),
        )
        notes.append(
            f"风险估计最多采用 {spec.risk_window} 个共同交易日，使用决策日及以前的后复权收益，预热期不计入收益。"
        )
    full = derived.filter(pl.col("trade_date") >= days[0])
    if set(days) - set(full["trade_date"].unique().to_list()):
        raise ValueError("样本存在整日行情缺失")
    coverage = {n: full[n].drop_nulls().len() for n in sorted(inputs)}
    counts = {
        "fields": coverage,
        "bars": full.height,
        "symbols": full["symbol"].n_unique(),
        "days": len(days),
        "eligible": full["eligible"].sum(),
        "unclassified": full["pool"].null_count(),
        "missing_status_stock": full.filter(
            (pl.col("pool") == "stock") & pl.col("risk_warning").is_null() & traded
        ).height,
    }
    if identities:
        counts["code_changes"] = identities
    if counts["missing_status_stock"]:
        notes.append(
            f"有 {counts['missing_status_stock']} 条股票成交记录缺风险标记，启用 ST 过滤时不入选。"
        )
    if any(k != "stock" and p.budget for k, p in spec.pools.items()):
        incomplete = full.filter(
            (pl.col("pool") != "stock")
            & traded
            & (pl.col("status").is_null() | pl.col("is_trading").is_null())
        ).height
        counts["missing_status_etf"] = incomplete
        if gross:
            counts["fund_distributions"] = distributions
            notes.append(
                "ETF 因子、收益标签与风险窗口用含息序列。按版本内除息事件在首个成交收盘价假设税前再投资，"
                + f"共 {distributions['count']} 次（预热 {distributions['warmup']} 次）。"
                + "执行仍用原价。账本按实际持仓记应收，不用假设再投资的资金下单。"
            )
        else:
            notes.append(
                "ETF 复权信号采用源表份额调整口径，现金分红按权益事件另记，不能等同含息再投资收益。"
            )
        if incomplete:
            rule = (
                "已按严格设置排除，且无法在缺状态日成交。"
                if spec.confirmed_etf_status
                else "按有效日线成交作为间接依据，缺少开盘时状态证明。"
            )
            notes.append(f"{incomplete} 条有成交的 ETF 日线缺少明确交易状态。" + rule)
    return Panel(full, days, indices, notes, counts, version, history)
