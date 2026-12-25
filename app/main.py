"""FastAPI application entry point."""
from __future__ import annotations

import logging

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes import analyser, platform
from app.core.config import Settings, get_settings
from app.core.store import TTLStore
from app.database.session import DEFAULT_DB_PATH, init_db, make_engine, make_session_factory
from app.models.request_models import HealthResponse
from app.module5_monitoring.experiment_repository import ExperimentRepository
from app.module5_monitoring.websocket_manager import WebSocketManager
from app.orchestration.experiment_orchestrator import ExperimentOrchestrator


def create_app(settings: Settings | None = None, db_path: Path | str | None = None) -> FastAPI:
    settings = settings or get_settings()
    logging.basicConfig(level=getattr(logging, settings.log_level, logging.INFO),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    app = FastAPI(
        title="Adaptive REST API Testing Platform (Modules 1-5)",
        version=settings.app_version,
        description="Behaviour-Preserving Synthetic Data Generation and Adaptive Workload Testing for REST APIs.",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:3000"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.upload_store = TTLStore(settings.result_ttl_seconds, settings.max_stored_uploads)
    app.state.result_store = TTLStore(settings.result_ttl_seconds, settings.max_stored_results)

    engine = make_engine(db_path if db_path is not None else DEFAULT_DB_PATH)
    init_db(engine)
    session_factory = make_session_factory(engine)
    repository = ExperimentRepository(session_factory)
    ws_manager = WebSocketManager()
    orchestrator = ExperimentOrchestrator(repository=repository, ws_manager=ws_manager)

    app.state.db_engine = engine
    app.state.repository = repository
    app.state.ws_manager = ws_manager
    app.state.orchestrator = orchestrator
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
    app.include_router(platform.router)
    return app


app = create_app()
