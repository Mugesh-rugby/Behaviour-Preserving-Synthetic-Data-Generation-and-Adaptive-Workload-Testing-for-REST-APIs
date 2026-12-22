"""Load Module 1's JSON output and validate it is usable by Module 2.

Reuses Module 1's own Pydantic contract (``app.models.api_models.AnalysisResult``)
rather than redefining it, so a change to Module 1's output shape is caught
here as a validation error instead of silently misreading fields.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.models.api_models import AnalysisResult

logger = logging.getLogger(__name__)

SUPPORTED_CONTRACT_NAME = "module1.api_model"
SUPPORTED_CONTRACT_MAJOR = "1"


class InputLoadError(Exception):
    """Raised when Module 1's output cannot be loaded or is unusable by Module 2."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _parse(raw: dict[str, Any]) -> AnalysisResult:
    try:
        result = AnalysisResult.model_validate(raw)
    except ValidationError as exc:
        raise InputLoadError(
            "INVALID_MODULE1_OUTPUT",
            f"The input does not match Module 1's output contract: {exc.error_count()} field(s) invalid "
            f"(first: {exc.errors()[0]['msg']} at {'.'.join(str(p) for p in exc.errors()[0]['loc'])}).",
        ) from exc

    if result.contract_name != SUPPORTED_CONTRACT_NAME:
        raise InputLoadError(
            "UNSUPPORTED_CONTRACT",
            f"Expected contract '{SUPPORTED_CONTRACT_NAME}', got '{result.contract_name}'.",
        )
    major = result.contract_version.split(".", 1)[0]
    if major != SUPPORTED_CONTRACT_MAJOR:
        raise InputLoadError(
            "UNSUPPORTED_CONTRACT_VERSION",
            f"Module 2 supports contract version {SUPPORTED_CONTRACT_MAJOR}.x, got '{result.contract_version}'.",
        )
    if not result.meta.analysis_performed:
        raise InputLoadError(
            "ANALYSIS_NOT_PERFORMED",
            "Module 1's analysis was not performed (the specification failed validation); "
            "there is no endpoint/schema information to build synthetic data from.",
        )
    if not result.schemas:
        raise InputLoadError(
            "NO_SCHEMAS",
            "Module 1's output contains no schemas; there is nothing to model as entities. "
            "Does the specification declare any request/response bodies?",
        )
    return result


def load_module1_result(source: str | Path | dict[str, Any]) -> AnalysisResult:
    """Load Module 1's output from a dict, a JSON file path, or a JSON string path-like.

    Raises :class:`InputLoadError` with a stable ``code`` on any problem, never
    a bare ``KeyError``/``TypeError`` from a malformed or unexpected shape.
    """
    if isinstance(source, dict):
        return _parse(source)

    path = Path(source)
    if not path.is_file():
        raise InputLoadError("FILE_NOT_FOUND", f"Module 1 output file not found: {path}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise InputLoadError("INVALID_JSON", f"Module 1 output is not valid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise InputLoadError("NOT_AN_OBJECT", "Module 1 output must be a JSON object at the top level.")
    logger.info("Loaded Module 1 output from %s (%d schemas, %d endpoints)", path, len(raw.get("schemas", [])), len(raw.get("endpoints", [])))
    return _parse(raw)
