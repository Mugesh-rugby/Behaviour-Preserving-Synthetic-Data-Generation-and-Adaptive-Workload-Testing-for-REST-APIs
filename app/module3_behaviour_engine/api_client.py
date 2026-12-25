"""Thin HTTP client: sends one :class:`PreparedRequest`, records what actually happened.

Kept deliberately free of any workflow/persona logic (the brief asks for the
API client to stay separate from workflow generation) - this module's only
job is "send this, tell me exactly what came back or went wrong".
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

import httpx

from app.module3_behaviour_engine.models import RequestResult
from app.module3_behaviour_engine.request_builder import PreparedRequest

_PATH_PARAM_RE = re.compile(r"\{[^}]+\}")


def _normalize_path(path: str) -> str:
    """Replace path parameter names with ``{}`` so ``/products/{id}`` matches ``/products/{product_id}``."""
    stripped = path.rstrip("/") or "/"
    return _PATH_PARAM_RE.sub("{}", stripped)


@dataclass(frozen=True)
class TargetPreflightResult:
    ok: bool
    error_code: str | None = None
    message: str | None = None
    missing_operations: list[str] = field(default_factory=list)
    discovered_operations: int = 0


def check_target_api(
    base_url: str,
    required_operations: list[str],
    *,
    timeout_seconds: float = 5.0,
    transport: httpx.BaseTransport | None = None,
) -> TargetPreflightResult:
    """Verify the target API is reachable and exposes every required endpoint.

    Checks ``GET /openapi.json`` on ``base_url`` before any persona workflow runs
    so connection failures and wrong target servers fail fast instead of turning
    into N failed workflows.
    """
    unique_required = list(dict.fromkeys(required_operations))
    try:
        with httpx.Client(base_url=base_url, timeout=timeout_seconds, transport=transport) as client:
            response = client.get("/openapi.json")
    except httpx.TimeoutException as exc:
        return TargetPreflightResult(
            ok=False,
            error_code="TARGET_API_UNREACHABLE",
            message=(
                f"Timed out connecting to target API at {base_url} after {timeout_seconds:.1f}s ({exc}). "
                "Start the target API server or verify --base-url before running Module 3."
            ),
        )
    except httpx.HTTPError as exc:
        return TargetPreflightResult(
            ok=False,
            error_code="TARGET_API_UNREACHABLE",
            message=(
                f"Cannot connect to target API at {base_url}: {exc}. "
                "Start the target API server or verify --base-url before running Module 3."
            ),
        )

    if response.status_code != 200:
        return TargetPreflightResult(
            ok=False,
            error_code="TARGET_OPENAPI_UNAVAILABLE",
            message=(
                f"Target API at {base_url} responded to GET /openapi.json with HTTP {response.status_code}. "
                "Verify that --base-url points to the intended e-commerce API server."
            ),
        )

    try:
        spec = response.json()
    except ValueError as exc:
        return TargetPreflightResult(
            ok=False,
            error_code="TARGET_OPENAPI_INVALID",
            message=f"Target API at {base_url}/openapi.json did not return valid JSON: {exc}",
        )

    paths = spec.get("paths") if isinstance(spec, dict) else None
    if not isinstance(paths, dict):
        return TargetPreflightResult(
            ok=False,
            error_code="TARGET_OPENAPI_INVALID",
            message=f"Target API at {base_url}/openapi.json is missing a valid 'paths' object.",
        )

    available: set[tuple[str, str]] = set()
    for raw_path, operations in paths.items():
        if not isinstance(operations, dict):
            continue
        norm_path = _normalize_path(raw_path)
        for method in operations:
            method_upper = method.upper()
            if method_upper in {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}:
                available.add((method_upper, norm_path))

    missing: list[str] = []
    for op_key in unique_required:
        parts = op_key.split(" ", 1)
        if len(parts) != 2:
            missing.append(op_key)
            continue
        method_upper = parts[0].upper()
        norm_path = _normalize_path(parts[1])
        if (method_upper, norm_path) not in available:
            missing.append(op_key)

    if missing:
        return TargetPreflightResult(
            ok=False,
            error_code="MISSING_REQUIRED_ENDPOINTS",
            message=(
                f"Target API at {base_url} is missing required endpoint(s): {', '.join(missing)}. "
                "Verify that --base-url points to a compatible e-commerce API."
            ),
            missing_operations=missing,
            discovered_operations=len(available),
        )

    return TargetPreflightResult(
        ok=True,
        discovered_operations=len(available),
    )


class ApiClient:
    """Wraps one ``httpx.Client`` for the duration of a simulation run. See
    ``__init__`` for the two ways to construct one (real HTTP vs. an
    in-process test client)."""

    def __init__(
        self,
        base_url: str | None = None,
        timeout_seconds: float = 10.0,
        transport: httpx.BaseTransport | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        """Either pass ``base_url`` (+ optionally ``transport``) to let this build its
        own ``httpx.Client``, or pass an already-built ``client`` directly - the latter
        is what tests use, via FastAPI's ``TestClient`` (itself an ``httpx.Client``
        subclass that can talk to an in-process ASGI app synchronously, which a bare
        ``httpx.ASGITransport`` cannot: that one is async-only)."""
        self._client = client or httpx.Client(base_url=base_url or "", timeout=timeout_seconds, transport=transport)

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "ApiClient":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def send(self, operation_key: str, prepared: PreparedRequest) -> tuple[RequestResult, object]:
        """Send ``prepared`` and return (:class:`RequestResult`, parsed JSON body or ``None``).

        The JSON body is returned separately (not stored on ``RequestResult``)
        because only the workflow executor's state manager needs it, and the
        report should stay small - ``RequestResult.extracted`` already records
        what was pulled *out* of it.
        """
        if prepared.error_type is not None:
            result = RequestResult(
                operation_key=operation_key, method=prepared.method, url=prepared.url,
                status_code=None, response_time_ms=0.0, success=False,
                sent=False,
                error_type=prepared.error_type, error_detail=prepared.error_detail,
                data_selections=prepared.data_selections,
            )
            return result, None

        start = time.perf_counter()
        try:
            response = self._client.request(
                prepared.method, prepared.url, headers=prepared.headers or None,
                params=prepared.query_params or None, json=prepared.json_body,
            )
        except httpx.TimeoutException as exc:
            elapsed_ms = (time.perf_counter() - start) * 1000
            return RequestResult(
                operation_key=operation_key, method=prepared.method, url=prepared.url,
                status_code=None, response_time_ms=elapsed_ms, success=False,
                sent=True, http_success=False,
                error_type="timeout", error_detail=str(exc),
                data_selections=prepared.data_selections,
            ), None
        except httpx.HTTPError as exc:
            elapsed_ms = (time.perf_counter() - start) * 1000
            return RequestResult(
                operation_key=operation_key, method=prepared.method, url=prepared.url,
                status_code=None, response_time_ms=elapsed_ms, success=False,
                sent=True, http_success=False,
                error_type="connection_error", error_detail=str(exc),
                data_selections=prepared.data_selections,
            ), None
        elapsed_ms = (time.perf_counter() - start) * 1000

        success = 200 <= response.status_code < 400
        body: object = None
        error_type = None
        error_detail = None
        if response.content:
            try:
                body = response.json()
            except ValueError as exc:
                error_type = "invalid_json"
                error_detail = str(exc)
        if not success and error_type is None:
            error_type = "http_error"
            error_detail = f"HTTP {response.status_code}"

        result = RequestResult(
            operation_key=operation_key, method=prepared.method, url=prepared.url,
            status_code=response.status_code, response_time_ms=elapsed_ms, success=success,
            sent=True, http_success=success,
            error_type=error_type, error_detail=error_detail,
            data_selections=prepared.data_selections,
        )
        return result, body
