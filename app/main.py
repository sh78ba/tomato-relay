import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel
from starlette.exceptions import HTTPException as HTTPError

from . import cloud, dispatch, orders, payments, riders, support, tracking
from .actors import router
from .auth import secret
from .limits import Limits, SharedLimits

WEB = Path(__file__).resolve().parent.parent / "web"
log = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def lifespan(app: FastAPI):
    secret()
    hosted = cloud.serverless()
    app.state.hosted = hosted
    async with AsyncConnectionPool(
        os.environ["DATABASE_URL"],
        min_size=0 if hosted else 1,
        max_size=5 if hosted else 12,
        open=False,
        timeout=10,
        kwargs={"prepare_threshold": None} if hosted else {},
        check=AsyncConnectionPool.check_connection if hosted else None,
    ) as pool:
        app.state.pool = pool
        if hosted:
            app.state.limits = SharedLimits(pool)
            yield
            return
        await pool.wait(timeout=10)
        app.state.limits = Limits()
        app.state.heartbeat = time.monotonic()
        app.state.gateway = tracking.Gateway()
        tasks = [
            asyncio.create_task(dispatch.worker(app)),
            asyncio.create_task(app.state.gateway.listen()),
        ]
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


class Error(BaseModel):
    code: str
    message: str


class Envelope(BaseModel):
    error: Error
    request_id: str


app = FastAPI(
    title="Tomato Live",
    version="0.6.0",
    lifespan=lifespan,
    responses={
        n: {"model": Envelope} for n in [401, 403, 404, 409, 422, 429, 500, 503]
    },
)
app.include_router(router)
app.include_router(orders.router)
app.include_router(riders.router)
app.include_router(payments.router)
app.include_router(tracking.router)
app.include_router(support.router)
app.mount("/static", StaticFiles(directory=WEB), name="static")


def failure(request, status, message):
    codes = {
        401: "unauthorized",
        403: "forbidden",
        404: "not_found",
        405: "method_not_allowed",
        409: "conflict",
        429: "rate_limited",
        422: "validation_error",
        500: "internal_error",
        503: "unavailable",
    }
    return JSONResponse(
        {
            "error": {"code": codes.get(status, "request_error"), "message": message},
            "request_id": request.state.uid,
        },
        status_code=status,
        headers={"WWW-Authenticate": "Bearer"} if status == 401 else {},
    )


@app.middleware("http")
async def trace(request: Request, call_next):
    request.state.uid = uuid4().hex
    start = time.monotonic()
    try:
        response = await call_next(request)
    except Exception as exc:
        log.error("request=%s exception=%s", request.state.uid, type(exc).__name__)
        response = failure(request, 500, "Internal server error")
    response.headers["X-Request-ID"] = request.state.uid
    response.headers["Cache-Control"] = "no-store"
    log.info(
        "request=%s method=%s status=%d ms=%.1f",
        request.state.uid,
        request.method,
        response.status_code,
        (time.monotonic() - start) * 1000,
    )
    return response


@app.exception_handler(HTTPError)
async def http_error(request: Request, exc: HTTPError):
    response = failure(request, exc.status_code, exc.detail)
    if exc.headers:
        response.headers.update(exc.headers)
    return response


@app.exception_handler(RequestValidationError)
async def invalid(request: Request, exc: RequestValidationError):
    first = exc.errors()[0]
    return failure(request, 422, ".".join(map(str, first["loc"])) + " " + first["msg"])


@app.get("/", include_in_schema=False)
async def home():
    return FileResponse(WEB / "index.html")


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/ready")
async def ready(request: Request):
    try:
        async with request.app.state.pool.connection() as db:
            await db.execute(
                "SELECT PostGIS_Version(), (SELECT order_id FROM offers LIMIT 1)"
            )
    except Exception:
        raise HTTPException(503, "Database unavailable") from None
    if (
        not request.app.state.hosted
        and time.monotonic() - request.app.state.heartbeat > 15
    ):
        raise HTTPException(503, "Dispatch worker stalled")
    return {"status": "ready"}
