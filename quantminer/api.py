"""Private browser API. Serve on server loopback only, accessed over SSH."""

from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path
from time import monotonic
from typing import Literal
import re
import threading

from fastapi import (
    FastAPI,
    WebSocket,
    WebSocketDisconnect,
    Request,
    Response,
    HTTPException,
    Query,
    Form,
    File,
    UploadFile,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.middleware.gzip import GZipMiddleware
from pydantic import Field, ValidationError

from quantminer import (
    store,
    auth,
    monitor,
    artifacts,
    services,
    registry,
    paper,
    knowledge,
    operations,
    versions,
)
from quantminer import quotes, private_api, read_http
from quantminer.runtime import ROOT, read, dump
from quantminer.spec import Strict, Experiment

WEB = ROOT / "frontend/dist"
failures = deque(maxlen=30)
queries = threading.BoundedSemaphore(2)
ident_pattern = r"^[a-f0-9]{32}$"


@asynccontextmanager
async def lifespan(app):
    store.init()
    yield


app = FastAPI(
    title="QuantMiner", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan
)
app.add_middleware(GZipMiddleware, minimum_size=2000, compresslevel=4)
app.include_router(private_api.router)


def problem(reason, status=400):
    return JSONResponse({"detail": str(reason)[:480]}, status_code=status)


def encoded(obj):
    return Response(dump(obj), media_type="application/json")


@app.exception_handler(ValueError)
@app.exception_handler(KeyError)
async def expected(req, exc):
    if isinstance(exc, ValidationError):
        return await fields(req, exc)
    return problem(exc, 404 if isinstance(exc, KeyError) else 422)


@app.exception_handler(RequestValidationError)
async def fields(req, exc):
    msgs = []
    for e in exc.errors()[:5]:
        msg = e["msg"].removeprefix("Value error, ")
        msgs.append(".".join(map(str, e["loc"])).removeprefix("body.") + " " + msg)
    return problem(" / ".join(msgs), 422)


@app.middleware("http")
async def protect(req, call_next):
    host = req.headers.get("host", "")
    if not re.fullmatch(r"(127\.0\.0\.1|localhost)(:\d{1,5})?", host):
        return problem("只允许 SSH 本地访问", 403)
    if req.headers.get("origin") not in (None, "http://" + host):
        return problem("来源不匹配", 403)
    path = req.url.path
    if req.method not in ("GET", "HEAD", "POST"):
        return problem("请求方法未开放", 405)
    if req.method == "POST":
        if req.headers.get("x-qm") != "workbench":
            return problem("缺少工作台标识", 403)
        size = req.headers.get("content-length", "")
        if not size.isdigit() or int(size) > (
            25 * 1024**2 if path in ("/api/library", "/api/illustration") else 1500000
        ):
            return problem("请求过大或缺少长度", 413)
    if path.startswith("/api/") and path not in ("/api/health", "/api/login"):
        role = await run_in_threadpool(auth.role_of, req.cookies.get(auth.COOKIE))
        if not role:
            return problem("登录已过期，请重新打开 QuantMiner", 401)
        req.state.role = role
        read_posts = {
            "/api/library/search",
            "/api/compare",
            "/api/compare-symbols",
            "/api/preflight",
            "/api/logout",
        }
        if role != "owner" and (
            req.method == "POST"
            and path not in read_posts
            or path in ("/api/preview", "/api/export")
        ):
            return problem("只读工作台没有写入权限", 403)
    res = await call_next(req)
    res.headers["Cache-Control"] = "no-store"
    res.headers["X-Content-Type-Options"] = "nosniff"
    res.headers["Referrer-Policy"] = "no-referrer"
    res.headers["X-Frame-Options"] = "DENY"
    res.headers["Content-Security-Policy"] = (
        "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; img-src 'self' data: blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    )
    return res


class Ticket(Strict):
    ticket: str = Field(max_length=100)


@app.get("/api/health")
def health():
    return {"service": "QuantMiner", "status": "up"}


@app.post("/api/login")
def signin(item: Ticket, response: Response):
    if len(failures) == failures.maxlen and monotonic() - failures[0] < 60:
        return problem("请稍后重试", 429)
    item = auth.redeem(item.ticket)
    if not item:
        failures.append(monotonic())
        return problem("一次性登录码已使用或超时", 401)
    token, role = item
    response.set_cookie(
        auth.COOKIE, token, httponly=True, samesite="strict", max_age=auth.TTL, path="/api"
    )
    return {"role": role}


@app.post("/api/logout")
def logout(req: Request, response: Response):
    auth.forget(req.cookies.get(auth.COOKIE))
    response.delete_cookie(auth.COOKIE, path="/api")
    return {"ok": True}


@app.get("/api/me")
def me(req: Request):
    return {
        "role": req.state.role,
        "snapshot": read(versions.CURRENT),
        "service": "QuantMiner",
        "repairable": operations.REPAIRABLE,
    }


@app.get("/api/status")
def status():
    return {"system": monitor.system(), "flow": monitor.flow(), "snapshot": read(versions.CURRENT)}


@app.get("/api/data")
def warehouse():
    return encoded(monitor.warehouse())


@app.get("/api/market")
def market(request: Request):
    return read_http.overview(request)


@app.get("/api/bars")
def bars(symbol: str, interval: str = "1d", limit: int = Query(150, ge=1, le=1500)):
    return encoded(monitor.prices(symbol, interval, limit))


@app.get("/api/dictionary")
def dictionary(req: Request):
    data = monitor.dictionary()
    if req.state.role != "owner":
        data["factors"] = [f for f in data["factors"] if not f["private"]]
    return data


class SQL(Strict):
    sql: str = Field(min_length=1, max_length=6000)


@app.post("/api/sql")
def sql(req: SQL):
    if not queries.acquire(timeout=1):
        return problem("查询队列已满", 429)
    try:
        return encoded(monitor.query(req.sql))
    finally:
        queries.release()


@app.post("/api/preflight")
def preflight(item: Experiment):
    return services.preflight(item)


@app.post("/api/plan")
def plan(item: operations.Repair):
    return services.plan(item)


class Submit(Strict):
    kind: str
    request_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{8,80}$")
    payload: dict
    confirmation: str | None = None


@app.get("/api/jobs")
def jobs(limit: int = Query(100, ge=1, le=500)):
    return encoded(store.job_rows(limit))


@app.post("/api/jobs")
def enqueue(item: Submit):
    return {"id": services.submit(item.kind, item.payload, item.request_id, item.confirmation)}


@app.get("/api/jobs/{ident}")
def detail(ident: str):
    return encoded(services.activity(ident))


@app.get("/api/jobs/{ident}/result")
def result(ident: str, request: Request):
    return read_http.report(request, ident)


class Action(Strict):
    action: Literal["cancel", "archive", "latest", "original", "same_data"]
    request_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{8,80}$")


@app.post("/api/jobs/{ident}")
def act(ident: str, item: Action):
    if item.action == "cancel":
        store.cancel(ident)
        return {"id": ident}
    if item.action == "archive":
        return artifacts.pin(ident)
    return {"id": services.replay(ident, item.action, item.request_id)}


class Compare(Strict):
    ids: list[str] = Field(min_length=2, max_length=8)


@app.post("/api/compare")
def compare(item: Compare):
    return encoded(services.compare(item.ids))


@app.get("/api/preview")
def preview(id: str):
    from quantminer.runtime import digest

    data = artifacts.public_preview(id)
    return {**data, "review_digest": digest(data)}


class Export(Strict):
    id: str = Field(pattern=ident_pattern)
    reviewed: bool = Field(strict=True)
    review_digest: str = Field(pattern=r"^[a-f0-9]{64}$")


@app.post("/api/export")
def export(item: Export):
    if not item.reviewed:
        raise ValueError("请先审核脱敏内容")
    from quantminer.showcase import html

    data = preview(item.id)
    if data.pop("review_digest") != item.review_digest:
        raise ValueError("报告与已审核内容不一致，请重新预览")
    return Response(
        html(data),
        media_type="text/html",
        headers={"Content-Disposition": 'attachment; filename="QuantMiner-report.html"'},
    )


class Entry(Strict):
    id: str | None = None
    rev: int | None = None
    body: dict


@app.get("/api/records/{kind}")
def records(kind: str):
    if kind not in registry.TYPES:
        raise ValueError("记录类别无效")
    if kind == "view":
        return encoded(registry.outcomes())
    return encoded(store.records(kind))


@app.post("/api/records/{kind}")
def save(kind: str, item: Entry):
    return encoded(registry.write(kind, item.body, item.id, item.rev))


@app.get("/api/paper")
def accounts():
    return encoded(paper.list_accounts())


@app.get("/api/paper/{ident}")
def account(ident: str):
    return encoded(
        {
            "account": paper.account_row(ident),
            "statements": paper.statements(ident),
            "events": paper.history(ident),
        }
    )


class Control(Strict):
    state: Literal["active", "paused", "stopped", "reduce", "liquidate", "daily_on", "daily_off"]
    reason: str = Field("", max_length=360)
    revision: int = Field(ge=1)


@app.post("/api/paper/{ident}")
def control(ident: str, item: Control):
    paper.control(ident, item.state, item.revision, item.reason)
    return {"ok": True}


@app.get("/api/library")
def library():
    return encoded(knowledge.listing())


@app.post("/api/library")
def add_document(
    card: str = Form(), request_id: str = Form(), file: UploadFile | None = File(None)
):
    info = knowledge.Card.model_validate_json(card)
    key = None
    if not re.fullmatch("[a-zA-Z0-9_-]{8,80}", request_id):
        raise ValueError("提交标识无效")
    if file:
        ext = Path(file.filename or "").suffix[1:].lower()
        key = knowledge.stage(file.file.read(24 * 1024 * 1024 + 1), ext)
    payload = {"title": info.title, "card": info.model_dump(mode="json"), "source": key}
    return {"id": store.queue("document", payload, request_id, 4)}


class Search(Strict):
    question: str
    limit: int = 6
    kind: str | None = None


@app.post("/api/library/search")
def search(item: Search):
    return encoded(knowledge.search(item.question, item.limit, item.kind))


@app.get("/api/library/{ident}")
def passages(ident: str, page: int | None = None):
    return encoded(knowledge.full_card(ident, page))


@app.get("/api/library/{ident}/file")
def original(ident: str):
    key = knowledge.passages(ident, 0)["metadata"].get("source")
    if not key:
        raise ValueError("此条未上传原文")
    return FileResponse(
        knowledge.source_path(key),
        media_type="application/octet-stream",
        filename=ident + "." + key.split(".")[-1],
    )


@app.get("/")
def root():
    if not (WEB / "index.html").is_file():
        return problem("请先完成前端构建", 503)
    return FileResponse(WEB / "index.html")


app.mount("/assets", StaticFiles(directory=WEB / "assets", check_dir=False), name="assets")


def event_version(token):
    """Send invalidations only. Authoritative data always comes from the REST routes."""
    from quantminer.runtime import digest

    if not auth.role_of(token):
        return None
    with store.db() as c:
        revision = c.execute("""select (select max(seq) from journal) as journal,
           (select max(updated) from accounts) as book,(select max(updated) from records) as records,
           (select max(created) from papers) as papers,
           (select max(id) from public.dag_run where dag_id='example_daily') as run,
           (select max(end_date) from public.task_instance where dag_id='example_daily') as task""").fetchone()
    return digest([revision, read(versions.CURRENT)])[:24]


@app.websocket("/api/events")
async def stream(ws: WebSocket):
    import asyncio

    host = ws.headers.get("host", "")
    if (
        not re.fullmatch(r"(127\.0\.0\.1|localhost)(:\d{1,5})?", host)
        or ws.headers.get("origin") != "http://" + host
    ):
        await ws.close(1008)
        return
    token = ws.cookies.get(auth.COOKIE)
    previous = await run_in_threadpool(event_version, token)
    if not previous:
        await ws.close(1008)
        return
    await ws.accept()
    try:
        while True:
            try:
                await asyncio.wait_for(ws.receive_text(), timeout=3)
                break
            except asyncio.TimeoutError:
                current = await run_in_threadpool(event_version, token)
                if not current:
                    await ws.close(1008)
                    return
                if previous != current:
                    await ws.send_json({"refresh": current})
                previous = current
    except WebSocketDisconnect:
        return


@app.get("/api/security")
def security(symbol: str):
    return encoded(quotes.security(symbol))


@app.post("/api/compare-symbols")
def compare_prices(req: quotes.CompareSymbols):
    return encoded(quotes.compare_symbols(req))


@app.get("/api/minutes")
def minute_status():
    return encoded(quotes.minute_audit())


@app.get("/api/news")
def news(term: str = Query("", max_length=80), kind: str = "announcements"):
    return encoded(quotes.events(term, kind))


@app.post("/api/illustration")
def add_image(file: UploadFile = File()):
    key = knowledge.stage_image(file.file.read(5 * 1024**2 + 1))
    return {"url": "/api/illustration/" + key}


@app.get("/api/illustration/{key}")
def picture(key: str):
    path = knowledge.image_file(key)
    if not path.exists():
        raise HTTPException(404, "图片不存在")
    return FileResponse(path)
