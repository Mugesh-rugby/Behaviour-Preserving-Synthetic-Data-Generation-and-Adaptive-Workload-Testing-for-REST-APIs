"""Request/response DTOs for the FastAPI layer (kept apart from the domain model)."""
from __future__ import annotations

from pydantic import BaseModel, Field, model_validator

from app.models.api_models import ApiSummary, ValidationStatus


class HealthResponse(BaseModel):
    status: str = "ok"
    service: str
    version: str


class ErrorResponse(BaseModel):
    code: str
    message: str


class UploadResponse(BaseModel):
    upload_id: str
    filename: str | None
    format: str
    size_bytes: int
    expires_in_seconds: int
    note: str = "Parsed specification is held in memory only and discarded after expiry."


class AnalyseRequest(BaseModel):
    """Exactly one of ``upload_id``, ``file_path``, ``url`` or ``spec`` must be given."""

    upload_id: str | None = Field(default=None, description="ID returned by the upload endpoint.")
    file_path: str | None = Field(
        default=None,
        description="Path of a .json/.yaml/.yml file inside an allowed specification directory.",
    )
    url: str | None = Field(default=None, description="Public http(s) URL of an OpenAPI document.")
    spec: dict | None = Field(default=None, description="The OpenAPI document itself, as JSON.")
    continue_on_error: bool = Field(
        default=False,
        description="Analyse as much as possible even if non-blocking validation errors exist.",
    )
    min_dependency_confidence: float | None = Field(default=None, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _exactly_one_source(self) -> "AnalyseRequest":
        provided = [
            name
            for name in ("upload_id", "file_path", "url", "spec")
            if getattr(self, name) not in (None, "")
        ]
        if len(provided) != 1:
            raise ValueError(
                "Provide exactly one of: upload_id, file_path, url, spec "
                f"(received {len(provided)})."
            )
        return self


class AnalyseResponse(BaseModel):
    analysis_id: str
    status: ValidationStatus
    analysis_performed: bool
    summary: ApiSummary
    results_url: str
    graph_url: str
    export_url: str
