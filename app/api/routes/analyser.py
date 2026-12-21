"""HTTP endpoints of Module 1."""
from __future__ import annotations

import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, Response

from app.core.config import Settings, get_settings
from app.core.store import TTLStore
from app.models.api_models import AnalysisResult
from app.models.request_models import AnalyseRequest, AnalyseResponse, ErrorResponse, UploadResponse
from app.module1_spec_analyser.exporter import graph_model_to_dict, result_graphml, result_to_dict
from app.module1_spec_analyser.loader import (
    LoadedSpec,
    SpecLoadError,
    load_from_bytes,
    load_from_path,
    load_from_url,
)
from app.module1_spec_analyser.pipeline import analyse_loaded, analyse_spec

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/analyser", tags=["Module 1 - Specification Analyser"])

ERROR_RESPONSES = {
    400: {"model": ErrorResponse}, 403: {"model": ErrorResponse}, 404: {"model": ErrorResponse},
    413: {"model": ErrorResponse}, 415: {"model": ErrorResponse}, 422: {"model": ErrorResponse},
    502: {"model": ErrorResponse}, 504: {"model": ErrorResponse},
}


def get_upload_store(request: Request) -> TTLStore[LoadedSpec]:
    return request.app.state.upload_store


def get_result_store(request: Request) -> TTLStore[AnalysisResult]:
    return request.app.state.result_store


SettingsDep = Annotated[Settings, Depends(get_settings)]
UploadStoreDep = Annotated["TTLStore[LoadedSpec]", Depends(get_upload_store)]
ResultStoreDep = Annotated["TTLStore[AnalysisResult]", Depends(get_result_store)]


def _http_error(exc: SpecLoadError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message})


def _get_result(store: TTLStore[AnalysisResult], analysis_id: str) -> AnalysisResult:
    result = store.get(analysis_id)
    if result is None:
        raise HTTPException(status_code=404, detail={"code": "ANALYSIS_NOT_FOUND",
                                                      "message": "Unknown or expired analysis_id."})
    return result


@router.post("/upload", response_model=UploadResponse, responses=ERROR_RESPONSES, summary="Upload an OpenAPI file")
def upload_spec(settings: SettingsDep, uploads: UploadStoreDep, file: UploadFile = File(...)) -> UploadResponse:
    """Upload a ``.json``/``.yaml``/``.yml`` OpenAPI file.

    The file is parsed and kept **in memory** for a limited time; pass the
    returned ``upload_id`` to ``/analyse``.
    """
    raw = file.file.read(settings.max_spec_size_bytes + 1)
    try:
        loaded = load_from_bytes(raw, file.filename, settings, source_type="upload")
    except SpecLoadError as exc:
        raise _http_error(exc) from exc
    upload_id = uploads.add(loaded)
    return UploadResponse(
        upload_id=upload_id, filename=file.filename, format=loaded.format,
        size_bytes=loaded.size_bytes, expires_in_seconds=settings.result_ttl_seconds,
    )


@router.post("/analyse", response_model=AnalyseResponse, responses=ERROR_RESPONSES, summary="Analyse a specification")
def analyse(
    body: AnalyseRequest, request: Request, settings: SettingsDep, uploads: UploadStoreDep, results: ResultStoreDep
) -> AnalyseResponse:
    """Analyse a specification given by ``upload_id``, ``file_path``, ``url`` or inline ``spec``.

    Loading problems (bad JSON/YAML, forbidden path, unreachable URL) return a 4xx/5xx
    error. A specification that loads but fails validation returns **200** with
    ``status = "invalid"``; the details are in the stored result.
    """
    try:
        if body.upload_id:
            loaded = uploads.get(body.upload_id)
            if loaded is None:
                raise HTTPException(status_code=404, detail={"code": "UPLOAD_NOT_FOUND",
                                                              "message": "Unknown or expired upload_id."})
        elif body.file_path:
            if not settings.allow_local_paths:
                raise SpecLoadError("LOCAL_PATHS_DISABLED", "Local file paths are disabled.", 403)
            loaded = load_from_path(body.file_path, settings, allowed_dirs=settings.allowed_spec_dirs)
        elif body.url:
            loaded = load_from_url(body.url, settings)
        else:
            assert body.spec is not None
            result = analyse_spec(
                body.spec, settings, continue_on_error=body.continue_on_error,
                min_dependency_confidence=body.min_dependency_confidence,
            )
            return _store_and_respond(result, results)
    except SpecLoadError as exc:
        raise _http_error(exc) from exc

    result = analyse_loaded(
        loaded, settings, continue_on_error=body.continue_on_error,
        min_dependency_confidence=body.min_dependency_confidence,
    )
    return _store_and_respond(result, results)


def _store_and_respond(result: AnalysisResult, results: TTLStore[AnalysisResult]) -> AnalyseResponse:
    analysis_id = results.add(result, key=result.meta.analysis_id)
    base = f"/api/v1/analyser/results/{analysis_id}"
    return AnalyseResponse(
        analysis_id=analysis_id, status=result.summary.validation_status,
        analysis_performed=result.meta.analysis_performed, summary=result.summary,
        results_url=base, graph_url=f"{base}/graph", export_url=f"{base}/export",
    )


@router.get("/results/{analysis_id}", response_model=AnalysisResult, response_model_exclude_none=True,
            responses=ERROR_RESPONSES, summary="Full analysis result (the Module 1 contract)")
def get_results(analysis_id: str, results: ResultStoreDep) -> AnalysisResult:
    return _get_result(results, analysis_id)


@router.get("/results/{analysis_id}/graph", responses=ERROR_RESPONSES, summary="Dependency graph")
def get_graph(
    analysis_id: str, results: ResultStoreDep, format: Literal["json", "graphml"] = "json"
) -> Response:
    """Dependency graph as JSON (nodes, edges, statistics) or GraphML."""
    result = _get_result(results, analysis_id)
    if format == "graphml":
        if not result.meta.analysis_performed:
            raise HTTPException(status_code=409, detail={"code": "NO_GRAPH", "message": "No analysis was performed."})
        return Response(content=result_graphml(result), media_type="application/graphml+xml")
    return JSONResponse({
        "graph": graph_model_to_dict(result.graph),
        "analysis": result.graph_analysis.model_dump(mode="json", exclude_none=True) if result.graph_analysis else None,
    })


@router.get("/results/{analysis_id}/export", responses=ERROR_RESPONSES, summary="Download the JSON contract")
def export_results(analysis_id: str, results: ResultStoreDep) -> Response:
    """Download the complete result as a JSON file."""
    result = _get_result(results, analysis_id)
    return JSONResponse(
        result_to_dict(result),
        headers={"Content-Disposition": f'attachment; filename="analysis_{analysis_id}.json"'},
    )
