"""FastAPI application entry point."""
from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import HTTPException
from fastapi.responses import JSONResponse

from app.api.routes import analyser
from app.core.config import Settings, get_settings
from app.core.store import TTLStore
from app.models.request_models import HealthResponse


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    logging.basicConfig(level=getattr(logging, settings.log_level, logging.INFO),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description="Analyses OpenAPI 3.x specifications and produces a structured API model and "
                    "operation dependency graph for the following project modules.",
    )
    app.state.upload_store = TTLStore(settings.result_ttl_seconds, settings.max_stored_uploads)
    app.state.result_store = TTLStore(settings.result_ttl_seconds, settings.max_stored_results)
    app.dependency_overrides[get_settings] = lambda: settings

    @app.exception_handler(HTTPException)
    async def http_exception_handler(_: Request, exc: HTTPException) -> JSONResponse:
        detail = exc.detail
        if isinstance(detail, dict) and "code" in detail:
            return JSONResponse(status_code=exc.status_code, content=detail)
        return JSONResponse(status_code=exc.status_code, content={"code": "HTTP_ERROR", "message": str(detail)})

    @app.get("/health", response_model=HealthResponse, tags=["System"])
    def health() -> HealthResponse:
        return HealthResponse(service=settings.app_name, version=settings.app_version)

    app.include_router(analyser.router)
    return app


app = create_app()
