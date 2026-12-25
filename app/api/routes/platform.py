"""Unified REST + WebSocket API routes for Modules 1–5."""
from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field

from app.core.config import PROJECT_ROOT, get_settings
from app.models.api_models import AnalysisResult
from app.module1_spec_analyser.loader import SpecLoadError, load_from_path, load_from_url
from app.module1_spec_analyser.pipeline import analyse_loaded, analyse_spec
from app.module5_monitoring.comparison_service import compare_experiments
from app.module5_monitoring.dashboard_service import build_dashboard_summary
from app.module5_monitoring.experiment_repository import ExperimentRepository
from app.module5_monitoring.report_service import render_experiment_markdown, render_intervals_csv
from app.module5_monitoring.websocket_manager import WebSocketManager
from app.orchestration.experiment_orchestrator import ExperimentOrchestrator, build_workflow_plan

router = APIRouter(tags=["Platform - Modules 1 to 5"])


class CreateProjectRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    description: str = ""
    base_url: str = "http://test"
    source_type: Literal["sample_ecommerce", "url", "analysis_id", "inline_spec"] = "sample_ecommerce"
    spec_url: str | None = None
    analysis_id: str | None = None
    spec: dict[str, Any] | None = None


class DatasetPreviewRequest(BaseModel):
    profile: Literal["small", "medium", "large"] = "small"
    seed: int = 42


class PreflightRequest(BaseModel):
    project_id: str
    base_url: str = "http://test"
    target_mode: Literal["demo_reference_api", "external_api"] = "demo_reference_api"


class RunExperimentRequest(BaseModel):
    project_id: str | None = None
    name: str = "Adaptive Workload Experiment"
    strategy: Literal["fixed", "adaptive", "fixed_vs_adaptive"] = "fixed_vs_adaptive"
    target_mode: Literal["demo_reference_api", "external_api"] = "demo_reference_api"
    base_url: str = "http://test"
    profile: Literal["baseline", "low", "medium", "high", "custom"] = "low"
    dataset_profile: Literal["small", "medium", "large"] = "small"
    seed: int = 42
    virtual_users: int = Field(default=2, ge=1, le=20)
    max_concurrency: int = Field(default=4, ge=1, le=10)
    duration_seconds: float = Field(default=20.0, gt=0, le=300)
    max_intervals: int = Field(default=6, ge=1, le=30)
    max_rps: float = Field(default=25.0, gt=0, le=50)
    latency_target_ms: float = Field(default=150.0, gt=0)
    ucb1_exploration_c: float = Field(default=1.414, ge=0)
    max_error_rate: float = Field(default=0.5, ge=0.0, le=1.0)
    authorized: bool = False
    allow_destructive: bool = False
    api_key: str | None = None
    run_async: bool = True


def _repo(request: Request) -> ExperimentRepository:
    return request.app.state.repository


def _orch(request: Request) -> ExperimentOrchestrator:
    return request.app.state.orchestrator


def _ws(request: Request) -> WebSocketManager:
    return request.app.state.ws_manager


def _load_project_analysis(repo: ExperimentRepository, project_id: str) -> tuple[dict[str, Any], AnalysisResult]:
    project = repo.get_project(project_id, include_analysis=True)
    if project is None:
        raise HTTPException(status_code=404, detail={"code": "PROJECT_NOT_FOUND", "message": "Unknown project_id."})
    analysis_dict = project.get("analysis") or {}
    return project, AnalysisResult.model_validate(analysis_dict)


@router.get("/api/v1/dashboard")
def get_dashboard(request: Request) -> dict[str, Any]:
    return build_dashboard_summary(_repo(request))


@router.get("/api/v1/projects")
def list_projects(request: Request) -> list[dict[str, Any]]:
    return _repo(request).list_projects()


@router.post("/api/v1/projects")
def create_project(body: CreateProjectRequest, request: Request) -> dict[str, Any]:
    settings = get_settings()
    try:
        if body.source_type == "sample_ecommerce":
            sample_path = PROJECT_ROOT / "sample_specs" / "ecommerce_api.yaml"
            loaded = load_from_path(str(sample_path), settings, allowed_dirs=(PROJECT_ROOT / "sample_specs",))
            result = analyse_loaded(loaded, settings)
            spec_source = "sample_specs/ecommerce_api.yaml"
        elif body.source_type == "url" and body.spec_url:
            loaded = load_from_url(body.spec_url, settings)
            result = analyse_loaded(loaded, settings)
            spec_source = body.spec_url
        elif body.source_type == "analysis_id" and body.analysis_id:
            stored = request.app.state.result_store.get(body.analysis_id)
            if stored is None:
                raise HTTPException(status_code=404, detail={"code": "ANALYSIS_NOT_FOUND", "message": "Unknown or expired analysis_id."})
            result = stored
            spec_source = f"analysis:{body.analysis_id}"
        elif body.source_type == "inline_spec" and body.spec is not None:
            result = analyse_spec(body.spec, settings)
            spec_source = "inline_spec"
        else:
            raise HTTPException(status_code=400, detail={"code": "INVALID_SOURCE", "message": "Invalid project specification source."})
    except SpecLoadError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}) from exc

    project_id = f"proj-{uuid.uuid4().hex[:8]}"
    auth_schemes = [
        {"name": s.name, "type": s.type, "category": s.category}
        for s in result.security_schemes
    ]
    return _repo(request).create_project(
        project_id=project_id,
        name=body.name,
        description=body.description,
        base_url=body.base_url,
        spec_source=spec_source,
        endpoint_count=len(result.endpoints),
        schema_count=len(result.schemas),
        dependency_count=len(result.dependencies),
        analysis_dict=result.model_dump(mode="json", exclude_none=True),
        auth_schemes=auth_schemes,
    )


@router.get("/api/v1/projects/{project_id}")
def get_project(project_id: str, request: Request) -> dict[str, Any]:
    project = _repo(request).get_project(project_id, include_analysis=True)
    if project is None:
        raise HTTPException(status_code=404, detail={"code": "PROJECT_NOT_FOUND", "message": "Unknown project_id."})
    return project


@router.post("/api/v1/projects/{project_id}/synthetic-data")
def generate_project_dataset(project_id: str, body: DatasetPreviewRequest, request: Request) -> dict[str, Any]:
    _, result = _load_project_analysis(_repo(request), project_id)
    return _orch(request).generate_dataset_preview(result, profile=body.profile, seed=body.seed)


@router.post("/api/v1/projects/{project_id}/workflows")
def get_project_workflows(project_id: str, request: Request) -> dict[str, Any]:
    project, result = _load_project_analysis(_repo(request), project_id)
    return build_workflow_plan(result, base_url=project.get("base_url") or "http://test")


@router.post("/api/v1/experiments/preflight")
def preflight_experiment(body: PreflightRequest, request: Request) -> dict[str, Any]:
    _, result = _load_project_analysis(_repo(request), body.project_id)
    return _orch(request).preflight(result, base_url=body.base_url, target_mode=body.target_mode)


@router.post("/api/v1/experiments/run")
def run_experiment(body: RunExperimentRequest, request: Request) -> dict[str, Any]:
    repo = _repo(request)
    if body.project_id:
        _, result = _load_project_analysis(repo, body.project_id)
    else:
        settings = get_settings()
        sample_path = PROJECT_ROOT / "sample_specs" / "ecommerce_api.yaml"
        loaded = load_from_path(str(sample_path), settings, allowed_dirs=(PROJECT_ROOT / "sample_specs",))
        result = analyse_loaded(loaded, settings)

    try:
        return _orch(request).start_experiment(
            result=result,
            project_id=body.project_id,
            name=body.name,
            strategy=body.strategy,
            base_url=body.base_url,
            target_mode=body.target_mode,
            profile=body.profile,
            dataset_profile=body.dataset_profile,
            seed=body.seed,
            virtual_users=body.virtual_users,
            max_concurrency=body.max_concurrency,
            duration_seconds=body.duration_seconds,
            max_intervals=body.max_intervals,
            max_rps=body.max_rps,
            latency_target_ms=body.latency_target_ms,
            ucb1_exploration_c=body.ucb1_exploration_c,
            max_error_rate=body.max_error_rate,
            authorized=body.authorized,
            allow_destructive=body.allow_destructive,
            api_key=body.api_key,
            run_async=body.run_async,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail={"code": "AUTHORIZATION_REQUIRED", "message": str(exc)}) from exc


@router.post("/api/v1/experiments/{experiment_id}/stop")
def stop_experiment(experiment_id: str, request: Request) -> dict[str, Any]:
    stopped = _orch(request).request_stop(experiment_id)
    return {"experiment_id": experiment_id, "stop_requested": stopped}


@router.get("/api/v1/experiments")
def list_experiments(request: Request, project_id: str | None = Query(default=None)) -> list[dict[str, Any]]:
    return _repo(request).list_experiments(project_id=project_id)


@router.get("/api/v1/experiments/compare")
def compare_two_experiments(a: str, b: str, request: Request) -> dict[str, Any]:
    repo = _repo(request)
    exp_a = repo.get_experiment(a)
    exp_b = repo.get_experiment(b)
    if exp_a is None or exp_b is None:
        raise HTTPException(status_code=404, detail={"code": "EXPERIMENT_NOT_FOUND", "message": "One or both experiment IDs were not found."})
    return compare_experiments(exp_a, exp_b)


@router.get("/api/v1/experiments/{experiment_id}")
def get_experiment(experiment_id: str, request: Request) -> dict[str, Any]:
    exp = _repo(request).get_experiment(experiment_id)
    if exp is None:
        raise HTTPException(status_code=404, detail={"code": "EXPERIMENT_NOT_FOUND", "message": "Unknown experiment_id."})
    return exp


@router.get("/api/v1/reports/{experiment_id}")
def get_experiment_report(
    experiment_id: str,
    request: Request,
    format: Literal["md", "json", "csv"] = "md",
):
    exp = _repo(request).get_experiment(experiment_id)
    if exp is None:
        raise HTTPException(status_code=404, detail={"code": "EXPERIMENT_NOT_FOUND", "message": "Unknown experiment_id."})
    if format == "json":
        return JSONResponse(
            content=exp,
            headers={"Content-Disposition": f'attachment; filename="{experiment_id}_report.json"'},
        )
    if format == "csv":
        return PlainTextResponse(
            content=render_intervals_csv(exp),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{experiment_id}_intervals.csv"'},
        )
    return PlainTextResponse(
        content=render_experiment_markdown(exp),
        media_type="text/markdown",
        headers={"Content-Disposition": f'attachment; filename="{experiment_id}_report.md"'},
    )


@router.websocket("/ws/monitoring")
async def monitoring_websocket(websocket: WebSocket) -> None:
    manager: WebSocketManager = websocket.app.state.ws_manager
    await manager.connect(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket)
