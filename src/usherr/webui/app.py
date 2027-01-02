"""FastAPI application factory with API routing and SPA static serving."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .. import __version__
from ..i18n import translate
from .routers import docs as docs_router
from .routers import jobs as jobs_router
from .routers import request_locale
from .routers import session as session_router
from .routers import settings as settings_router
from .routers import setup as setup_router
from .routers import system as system_router
from .routers import users as users_router
from .routers import webhooks as webhooks_router
from .routers.system import ensure_ring_handler

STATIC_DIR = Path(__file__).resolve().parent / "static"

_FALLBACK_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>usherr Web UI</title>
  <style>
    body { font-family: system-ui, sans-serif; margin: 3rem auto; max-width: 40rem;
           line-height: 1.5; color: #1f2937; padding: 0 1rem; }
    code { background: #f3f4f6; padding: 0.1rem 0.3rem; border-radius: 4px; }
    a { color: #4f46e5; }
  </style>
</head>
<body>
  <h1>usherr Web UI</h1>
  <p>The bundled React SPA has not been built into this installation.</p>
  <p>The API is running. Browse the documentation index at
     <a href="/api/docs">/api/docs</a>, or check the session endpoint at
     <a href="/api/session">/api/session</a>.</p>
  <p>Build the frontend (<code>npm run build</code>) to populate
     <code>src/usherr/webui/static</code>.</p>
</body>
</html>
"""


def create_app(runtime: Any) -> FastAPI:
    app = FastAPI(
        title="usherr",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.runtime = runtime
    ensure_ring_handler()

    @app.exception_handler(RequestValidationError)
    async def _validation_error_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        errors: list[str] = []
        for error in exc.errors():
            location = ".".join(str(part) for part in error.get("loc", ()))
            message = str(error.get("msg", "invalid value"))
            errors.append(f"{location}: {message}" if location else message)
        if errors:
            detail = errors[0]
        else:
            detail = translate(
                "api.http.validationError",
                locale=request_locale(request),
                default="Validation error",
            )
        return JSONResponse(status_code=422, content={"detail": detail, "errors": errors})

    @app.middleware("http")
    async def _sliding_session_middleware(request: Request, call_next: Any) -> Any:
        response = await call_next(request)
        manager = getattr(runtime, "session_manager", None)
        session = getattr(request.state, "auth", None)
        if manager is not None and session is not None and not response.headers.get("set-cookie"):
            manager.set_cookie(
                response,
                str(session["sid"]),
                secure=manager.needs_secure(request),
            )
        return response

    for router in (
        session_router.router,
        users_router.router,
        setup_router.router,
        settings_router.router,
        webhooks_router.router,
        jobs_router.router,
        system_router.router,
        docs_router.router,
    ):
        app.include_router(router, prefix="/api")

    static_override = getattr(runtime, "static_dir", None)
    static_root = Path(static_override) if static_override else STATIC_DIR
    index_file = static_root / "index.html"
    if (static_root / "assets").is_dir():
        app.mount(
            "/assets",
            StaticFiles(directory=str(static_root / "assets")),
            name="assets",
        )

    def _not_found_detail(request: Request) -> str:
        return translate(
            "api.http.notFound",
            locale=request_locale(request),
            default="Not Found",
        )

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa_fallback(full_path: str, request: Request) -> Any:
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail=_not_found_detail(request))
        no_store = {"Cache-Control": "no-store"}
        if index_file.is_file() and static_root.is_dir():
            if full_path:
                candidate = (static_root / full_path).resolve()
                try:
                    candidate.relative_to(static_root.resolve())
                except ValueError:
                    raise HTTPException(
                        status_code=404, detail=_not_found_detail(request)
                    ) from None
                if candidate.is_file():
                    headers = no_store if candidate.suffix.lower() == ".html" else None
                    return FileResponse(candidate, headers=headers)
            return FileResponse(index_file, headers=no_store)
        return HTMLResponse(_FALLBACK_HTML, headers=no_store)

    return app


__all__ = ["STATIC_DIR", "create_app"]
