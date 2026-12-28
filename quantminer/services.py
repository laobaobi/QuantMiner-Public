"""The only submission path for private UI and Python clients."""

from datetime import date
from pydantic import Field
from quantminer import store, artifacts, versions, operations, portfolio
from quantminer.factors import requested, columns
from quantminer.runtime import digest, read
from quantminer.spec import Strict, Experiment


class Start(Strict):
    title: str = Field(min_length=1, max_length=70)
    at: date
    spec: Experiment
    auto_settle: bool = False
    source: str | None = Field(None, pattern="^[a-f0-9]{32}$")


class Advance(Strict):
    id: str = Field(pattern="^[a-f0-9]{32}$")
    revision: int = Field(ge=1)
    at: date


class Daily(Strict):
    confirm: bool = False


def checked(spec):
    if spec.views:
        from quantminer.registry import registered_views

        registered_views(spec)
    if spec.model.startswith("custom_"):
        from quantminer.training import model_task

        model_task(spec.model)
    version = versions.manifest(spec.version)
    from quantminer.features import inputs, dependencies

    fields = inputs(spec, columns(spec))
    required = {
        "daily_bars",
        "trading_calendar",
        "instruments",
        "adj_factors",
        "trading_status",
        "index_bars",
        "corporate_actions",
    }
    from quantminer.panel import requires_etf_directory

    if requires_etf_directory(spec, version):
        required.update(["etf_profiles", "industry_members"])
    required.update(dependencies(fields))
    if spec.costs.execution in ("twap", "window_vwap"):
        required.add("minute_bars_5m")
    if str(spec.end) > version["content"]["as_of"]:
        raise ValueError("区间结束日晚于研究版本 " + version["content"]["as_of"])
    missing = required - set(version["content"]["sql"])
    if missing:
        raise ValueError("缺少研究数据集 " + ", ".join(sorted(missing)))
    return spec.params(version=version["version"]), sorted(required)


def preflight(spec):
    s, required = checked(spec)
    from quantminer.features import inputs, lookback, VALUE

    fields = inputs(s, columns(s))
    note = "依赖声明通过。交易日、字段覆盖与持仓级检查在任务中执行。行情及后复权按冻结版本重建。"
    if fields & VALUE:
        note += (
            "估值仅用当日已采记录，市值另限供应商直接报告。"
            if s.valuation_knowledge == "observed"
            else "估值按交易日重建，可能使用后来披露的股本或修订。"
        )
    return {
        "version": s.version,
        "tables": required,
        "fields": sorted(fields),
        "factors": list(requested(s)),
        "lookback": lookback(s),
        "status": "declared",
        "note": note,
    }


def plan(repair):
    preview = operations.plan(repair)
    return {
        "native": preview,
        "scope": repair.model_dump(mode="json"),
        "confirmation": digest([repair.model_dump(mode="json"), preview]),
    }


def submit(kind, payload, request_id=None, confirmation=None):
    rid = request_id or store.key()
    priority = 2
    if kind in ("backtest", "evaluate"):
        model, _ = checked(Experiment.model_validate(payload))
        body = model.model_dump(mode="json")
        priority = 2 if kind == "backtest" else 3
    elif kind == "portfolio":
        mix = portfolio.Mix.model_validate(payload)
        from quantminer.lineage import decisions

        with decisions(mix.weights):
            return store.queue(kind, mix.model_dump(mode="json"), rid, priority)
    elif kind == "paper_open":
        req = Start.model_validate(payload)
        if req.spec.tuning:
            raise ValueError("请先完成选参，模拟账户只接受明确的策略参数")
        exp, _ = checked(req.spec)
        body = {
            "title": req.title,
            "id": digest(["paper", rid])[:32],
            "at": str(req.at),
            "version": exp.version,
            "spec": exp.model_dump(mode="json"),
        }
        body["auto_settle"] = req.auto_settle
        if req.source:
            source = artifacts.read_result(req.source)
            if not source.get("daily") or source.get("version") != exp.version:
                raise ValueError("建账需要同版回测")
            original = Experiment.model_validate(source["spec"])
            if original.params(capital=exp.capital) != exp:
                raise ValueError("策略或数据已被改动，须重新回测")
            if source.get("mix"):
                if source["mix"]["mode"] != "shared" or not source.get("strategies"):
                    raise ValueError("请选择带有子策略记录的共享资金组合")
                if set(source["strategies"]) != set(source["mix"]["weights"]):
                    raise ValueError("共享组合的子策略记录与资金权重不一致")
                body["legs"] = {"strategies": source["strategies"], "mix": source["mix"]}
            body["source"] = req.source
            from quantminer.lineage import decisions

            children = source["strategies"] if "legs" in body else {}
            with decisions(children or [req.source], portfolio=req.source if children else None):
                return store.queue(kind, body, rid, 1)
        priority = 1
    elif kind == "paper":
        step = Advance.model_validate(payload)
        body = {**step.model_dump(mode="json"), "version": versions.manifest()["version"]}
        priority = 1
    elif kind == "repair":
        r = operations.Repair.model_validate(payload)
        if plan(r)["confirmation"] != confirmation:
            raise ValueError("请先预览并确认当前补采计划")
        body = r.model_dump(mode="json")
        priority = 1
    elif kind in ("freeze", "daily"):
        if not Daily.model_validate(payload).confirm:
            raise ValueError("请先确认数据操作")
        body = {}
        priority = 0
    elif kind == "validate":
        snap = versions.manifest(payload.get("version"))
        body = {"day": snap["content"]["as_of"], "version": snap["version"]}
        priority = 1
    else:
        raise ValueError("未知任务类型")
    return store.queue(kind, body, rid, priority)


def backtest(spec: Experiment, *, evaluate_only=False, request_id=None):
    """Submit from VS Code. No browser or separate research engine is required."""
    return submit(
        "evaluate" if evaluate_only else "backtest", spec.model_dump(mode="json"), request_id
    )


def replay(ident, mode, rid):
    run = store.lookup(ident)
    if run["kind"] == "portfolio" and run["state"] == "succeeded":
        from quantminer.lineage import verify

        verify(run)
        if mode == "original" and run["summary"]["code"] != digest(artifacts.snapshot_code()):
            raise ValueError(
                "组合代码已变更。使用 tools.reproduce 在隔离目录验证原版，或按原选券路径重跑。"
            )
        if mode not in ("same_data", "original"):
            raise ValueError("组合需要固定策略决策。新版数据请先重跑各策略。")
        return submit("portfolio", run["payload"], rid)
    if run["kind"] not in ("backtest", "evaluate") or run["state"] == "expired":
        raise ValueError("只支持单策略研究重跑")
    body = run["payload"].copy()
    body.pop("_replay", None)
    if mode == "latest":
        body["version"] = None
    elif mode == "original":
        if run["state"] != "succeeded":
            raise ValueError("缺少可验证的原始计算环境")
        artifacts.read_result(ident)
        snapshot = store.output(run)
        meta = read(snapshot / "manifest.json")
        if meta["code"] != digest(artifacts.snapshot_code()):
            from quantminer.replay import enqueue

            return enqueue(run, rid)
    elif mode != "same_data":
        raise ValueError("请选择重现方式")
    return submit(run["kind"], body, rid)


def compare(idents):
    if not 2 <= len(idents) <= 8 or len(set(idents)) != len(idents):
        raise ValueError("请选择 2 至 8 个不同回测")
    return portfolio.compare(artifacts.read_result(x) for x in idents)


def activity(ident):
    job = store.lookup(ident)
    with store.db() as c:
        rows = c.execute(
            "select event_at,message from journal where job_id=%s order by seq desc limit 160",
            (ident,),
        ).fetchall()
    return {"job": job, "log": rows[::-1]}
