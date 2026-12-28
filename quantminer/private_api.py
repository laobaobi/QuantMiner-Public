"""Additional private, read-only views. Account/queue operations remain in api.py."""

from fastapi import APIRouter, HTTPException, Request

from quantminer import series_http

router = APIRouter(prefix="")
router.include_router(series_http.router)


@router.get("/api/research/handbook")
def handbook(request: Request):
    if getattr(request.state, "role", None) != "owner":
        raise HTTPException(403, "仅本人可阅读工作区文件")
    from quantminer.handbook import examples, operations

    return {"examples": examples(), "operations": operations()}


@router.get("/api/research/drafts")
def drafts(request: Request):
    if getattr(request.state, "role", None) != "owner":
        raise HTTPException(403, "只有本人可以查看草稿")
    from quantminer.studio import discover

    return discover()


@router.get("/api/storage/retention")
def retention(request: Request):
    if getattr(request.state, "role", None) != "owner":
        raise HTTPException(403, "只有本人可以查看归档回执")
    from quantminer.storage_review import summary

    return summary()


@router.get("/api/research/notebook")
def notebook(request: Request):
    if getattr(request.state, "role", None) != "owner":
        raise HTTPException(403, "只有本人可以查看笔记工作目录")
    from quantminer import notefiles, notes

    with series_http.slot():
        state = notes.status()
    return {
        "root": str(notefiles.root()),
        "errors": state["errors"],
        "rows": [{k: v for k, v in r.items() if k != "signature"} for r in state["rows"]],
    }


@router.get("/api/research/links")
def links(request: Request, subject: str):
    series_http.require_reader(request)
    from quantminer.reference_links import links as related

    with series_http.slot():
        return related(subject)


@router.get("/api/research/passage")
def passage(request: Request, id: str, page: int, part: int):
    if getattr(request.state, "role", None) != "owner":
        raise HTTPException(403, "仅本人可逐段获取原文")
    from quantminer.library_evidence import passage as pinpoint

    return pinpoint(id, page, part)


@router.get("/api/research/action-gaps")
def action_gaps(request: Request, version: str):
    series_http.require_reader(request)
    from quantminer.monitor import action_exceptions

    with series_http.slot():
        return action_exceptions(version)


@router.get("/api/research/fund-review")
def fund_review(request: Request, version: str):
    series_http.require_reader(request)
    from quantminer.monitor import fund_review as review

    with series_http.slot():
        return review(version)


@router.get("/api/research/index-review")
def index_review(request: Request, version: str):
    series_http.require_reader(request)
    from quantminer.monitor import index_review as review

    with series_http.slot():
        return review(version)


@router.get("/api/research/valuation")
def valuation(request: Request, id: str):
    series_http.require_reader(request)
    from quantminer.valuation_review import review

    with series_http.slot():
        return review(id)


@router.get("/api/research/paper-valuation")
def paper_valuation(request: Request, id: str, revision: int, version: str, shadow: bool = False):
    series_http.require_reader(request)
    from quantminer.valuation_review import paper_review

    with series_http.slot():
        return paper_review(id, revision, version, shadow)


@router.get("/api/research/challenger")
def challenger(request: Request, baseline: str, candidate: str):
    series_http.require_reader(request)
    from quantminer.challenger import review
    from quantminer.model_board import describe

    with series_http.slot():
        pair = review(baseline, candidate)
        return {**pair, "board": describe(pair)}


@router.get("/api/research/risk")
def risk_report(
    request: Request,
    id: str,
    version: str,
    until: str,
    window: int = 60,
    revision: int | None = None,
):
    series_http.require_reader(request)
    from quantminer import artifacts, risk_review

    if window not in risk_review.WINDOWS or (revision is not None and revision < 1):
        raise ValueError("风险复盘的窗口或账本修订号无效")
    with series_http.slot():
        if revision is not None:
            return risk_review.paper(id, revision, version, until, window)
        return risk_review.backtest(artifacts.read_result(id), version, until, window)


@router.get("/api/research/paper-report")
def statement_report(
    request: Request, id: str, revision: int, frequency: str, until: str | None = None
):
    series_http.require_reader(request)
    from quantminer.paper_report import fetch

    with series_http.slot():
        return fetch(id, revision, frequency, until)


@router.get("/api/research/paper-report.pdf")
def statement_pdf(request: Request, id: str, revision: int, frequency: str, until: str, proof: str):
    if getattr(request.state, "role", None) != "owner":
        raise HTTPException(403, "仅本人可下载私有账本报告")
    from fastapi import Response

    from quantminer.paper_report import fetch, render

    with series_http.slot():
        doc = fetch(id, revision, frequency, until)["report"]
        pdf = render(doc, proof)
        return Response(
            pdf,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="QuantMiner-{doc["type"]}-{doc["last"]}.pdf"'
            },
        )


@router.get("/api/research/paper-check")
def inspect_origin(request: Request, id: str):
    """A non-binding preflight. The worker independently checks at execution."""
    if getattr(request.state, "role", None) != "owner":
        raise HTTPException(403, "仅本人可核验模拟来源")
    from quantminer import artifacts, paper
    from quantminer.spec import Experiment

    with series_http.slot(timeout=1):
        report = artifacts.read_result(id)
        inputs = report.get("strategies") or {"single": report.get("spec")}
        if not report.get("daily") or not report.get("version"):
            raise ValueError("模拟建账需要已完成的回测")
        if report.get("mix") and (
            report["mix"]["mode"] != "shared" or set(inputs) != set(report["mix"]["weights"])
        ):
            raise ValueError("组合模拟须用含完整子策略记录的共享资金回测")
        try:
            args = {k: Experiment.model_validate(v) for k, v in inputs.items()}
            stamp = paper.strategy_code(args, source=id, version=report["version"])
        except (KeyError, ValueError) as exc:
            reason = str(exc)[:250] if isinstance(exc, ValueError) else "依赖的回测或因子不存在"
            return {
                "ok": False,
                "reason": reason,
                "dependencies": sorted(report.get("strategies") or {}),
            }
        return {"ok": True, "version": report["version"], "code": stamp}
