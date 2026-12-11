"""ASGI entrypoint: web app + REST API (FastAPI) and the MCP endpoint at /mcp."""

import json
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles

from .api import router
from .config import settings
from .db import DBError, db
from .mcp_server import mcp, protected_mcp_app
from .service import ServiceError

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


@asynccontextmanager
async def lifespan(_: FastAPI):
    async with mcp.session_manager.run():
        yield
    await db.close()


web = FastAPI(title="DivideWise", lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json")
web.include_router(router)


@web.exception_handler(ServiceError)
async def service_error(_: Request, exc: ServiceError):
    return JSONResponse({"detail": exc.message}, status_code=exc.status)


@web.exception_handler(DBError)
async def db_error(_: Request, exc: DBError):
    return JSONResponse({"detail": f"Database error: {exc.message}"}, status_code=502)


@web.get("/health", response_class=PlainTextResponse)
async def health() -> str:
    return "ok"


@web.get("/config.js")
async def config_js() -> Response:
    body = "window.DW_CONFIG = " + json.dumps(
        {"supabaseUrl": settings.supabase_url, "supabasePublishableKey": settings.supabase_publishable_key}
    ) + ";"
    return Response(body, media_type="application/javascript", headers={"Cache-Control": "no-store"})


@web.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})


web.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


async def app(scope, receive, send):
    """Route /mcp to the MCP transport, everything else (and lifespan) to FastAPI."""
    if scope["type"] == "http" and scope["path"].rstrip("/") == "/mcp":
        scope = dict(scope, path="/mcp")
        return await protected_mcp_app(scope, receive, send)
    return await web(scope, receive, send)
