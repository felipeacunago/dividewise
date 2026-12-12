"""ASGI entrypoint. One image, two roles (APP_ROLE):

* web: the Spanish UI and its REST API, deployed behind IAP.
* mcp: the MCP endpoint at /mcp and its OAuth endpoints (plus /health), public but token-protected.
"""

import json
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles

from .api import router
from .consent import router as consent_router
from .config import settings
from .db import DBError, db
from .mcp_server import mcp, mcp_app
from .service import ServiceError

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


@asynccontextmanager
async def lifespan(_: FastAPI):
    async with mcp.session_manager.run():
        yield
    await db.close()


web = FastAPI(title="DivideWise", lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json")
web.include_router(router)
web.include_router(consent_router)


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
    body = "window.DW_CONFIG = " + json.dumps({"mcpUrl": f"{settings.mcp_public_url}/mcp" if settings.mcp_public_url else ""}) + ";"
    return Response(body, media_type="application/javascript", headers={"Cache-Control": "no-store"})


@web.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})


class RevalidatedStaticFiles(StaticFiles):
    """Make browsers check for a new version on every load (a cheap 304 when unchanged).

    Without Cache-Control they may keep running an old app.js against a newer API after a deploy.
    """

    def file_response(self, *args, **kwargs) -> Response:
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


web.mount("/static", RevalidatedStaticFiles(directory=STATIC_DIR), name="static")


async def app(scope, receive, send):
    """mcp role: everything but /health goes to the MCP app (MCP + OAuth routes, 404 otherwise).
    web role: FastAPI. Lifespan always goes to FastAPI, which runs the MCP session manager."""
    if scope["type"] == "http":
        path = scope["path"].rstrip("/") or "/"
        if settings.app_role == "mcp":
            if path != "/health":
                return await mcp_app(dict(scope, path=path), receive, send)
        elif path == "/mcp":
            return await JSONResponse({"detail": "MCP is served by the dividewise-mcp service"}, status_code=404)(
                scope, receive, send
            )
    return await web(scope, receive, send)
