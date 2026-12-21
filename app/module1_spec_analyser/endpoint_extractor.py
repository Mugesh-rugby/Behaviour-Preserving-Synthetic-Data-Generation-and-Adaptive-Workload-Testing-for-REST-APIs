"""Endpoint extraction: one :class:`EndpointInfo` per ``path`` x ``method``.

Nothing is skipped silently: malformed or unsupported operations produce an
``OPERATION_SKIPPED`` warning so that the caller can see what was left out.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

from app.models.api_models import (
    EndpointInfo,
    Issue,
    LinkInfo,
    ParameterInfo,
    RequestBodyInfo,
    ResponseInfo,
    SchemaNode,
    Severity,
)

from .constants import PARAMETER_LOCATIONS, classify_path_item_key, escape_pointer_token
from .naming import analyse_path, classify_operation
from .ref_resolver import RefError, RefResolver
from .schema_analyser import SchemaAnalyser
from .security_analyser import SecurityAnalyser

logger = logging.getLogger(__name__)


@dataclass
class ExtractionResult:
    endpoints: list[EndpointInfo] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)


def generate_operation_id(method: str, path: str) -> str:
    """Deterministic fallback operationId, e.g. ``post_orders_order_id_items``."""
    slug = re.sub(r"[^A-Za-z0-9]+", "_", path).strip("_")
    return f"{method.lower()}_{slug}" if slug else method.lower()


class EndpointExtractor:
    """Extract operations, parameters, request bodies, responses and security."""

    def __init__(
        self,
        spec: dict,
        resolver: RefResolver,
        schema_analyser: SchemaAnalyser,
        security_analyser: SecurityAnalyser,
    ) -> None:
        self.spec = spec
        self.resolver = resolver
        self.schemas = schema_analyser
        self.security = security_analyser
        self.result = ExtractionResult()

    # -- helpers ----------------------------------------------------------
    def _warn(self, code: str, message: str, location: str | None = None) -> None:
        self.result.issues.append(Issue(severity=Severity.WARNING, code=code, message=message, location=location))

    def _deref(self, obj: Any, location: str) -> Any:
        try:
            target, _ = self.resolver.deref(obj)
            return target
        except RefError as exc:
            self._warn("REF_RESOLUTION_FAILED", f"Could not resolve '{exc.ref}': {exc.reason}.", location)
            return None

    # -- main loop --------------------------------------------------------
    def extract(self) -> ExtractionResult:
        paths = self.spec.get("paths")
        if not isinstance(paths, dict):
            return self.result

        for path, raw_item in paths.items():
            if isinstance(path, str) and path.startswith("x-"):
                continue
            location = f"#/paths/{escape_pointer_token(str(path))}"
            if not isinstance(path, str) or not path.startswith("/"):
                self._warn("OPERATION_SKIPPED", f"Path '{path}' is invalid; all its operations were skipped.", location)
                continue
            item = self._deref(raw_item, location)
            if not isinstance(item, dict):
                self._warn("OPERATION_SKIPPED", f"Path item '{path}' is not an object; skipped.", location)
                continue

            path_params = self._parameters(item.get("parameters"), f"{location}/parameters")
            for key, op in item.items():
                kind = classify_path_item_key(key)
                op_location = f"{location}/{key}"
                if kind == "method":
                    if not isinstance(op, dict):
                        self._warn("OPERATION_SKIPPED", f"{str(key).upper()} {path} is not an object; skipped.", op_location)
                        continue
                    self.result.endpoints.append(self._build_endpoint(path, key, op, path_params, op_location))
                elif kind in {"unsupported_method", "unknown"}:
                    self._warn("OPERATION_SKIPPED", f"'{key}' on '{path}' is not a supported HTTP method; skipped.", op_location)
        return self.result

    # -- operation --------------------------------------------------------
    def _build_endpoint(
        self,
        path: str,
        method_key: str,
        op: dict,
        path_params: dict[tuple[str, str], ParameterInfo],
        location: str,
    ) -> EndpointInfo:
        method = method_key.upper()
        merged = dict(path_params)
        for param in self._parameters(op.get("parameters"), f"{location}/parameters").values():
            merged[(param.name, param.location)] = param  # operation-level overrides path-level

        operation_id = op.get("operationId") if isinstance(op.get("operationId"), str) and op.get("operationId") else None
        tags = [t for t in op.get("tags", []) if isinstance(t, str)] if isinstance(op.get("tags"), list) else []
        info = analyse_path(path)

        return EndpointInfo(
            operation_key=f"{method} {path}",
            operation_id=operation_id or generate_operation_id(method, path),
            operation_id_generated=operation_id is None,
            path=path,
            method=method,
            summary=op.get("summary") if isinstance(op.get("summary"), str) else None,
            description=op.get("description") if isinstance(op.get("description"), str) else None,
            tags=tags,
            deprecated=op.get("deprecated") is True,
            operation_kind=classify_operation(method, path),
            resource_entity=info.resource_entity,
            parameters=list(merged.values()),
            request_body=self._request_body(op.get("requestBody"), f"{location}/requestBody"),
            responses=self._responses(op.get("responses"), f"{location}/responses"),
            security=self.security.resolve_operation(op, location),
        )

    # -- parameters -------------------------------------------------------
    def _parameters(self, raw: Any, location: str) -> dict[tuple[str, str], ParameterInfo]:
        parameters: dict[tuple[str, str], ParameterInfo] = {}
        if not isinstance(raw, list):
            return parameters
        for index, item in enumerate(raw):
            loc = f"{location}/{index}"
            param = self._deref(item, loc)
            if not isinstance(param, dict):
                continue
            name, where = param.get("name"), param.get("in")
            if not isinstance(name, str) or where not in PARAMETER_LOCATIONS:
                self._warn("PARAMETER_SKIPPED", "Parameter without valid 'name'/'in' was skipped.", loc)
                continue
            schema_node: SchemaNode | None = None
            if "schema" in param:
                schema_node = self.schemas.analyse(param["schema"])
            elif isinstance(param.get("content"), dict) and param["content"]:
                first = next(iter(param["content"].values()))
                if isinstance(first, dict) and "schema" in first:
                    schema_node = self.schemas.analyse(first["schema"])
            parameters[(name, where)] = ParameterInfo(
                name=name,
                location=where,
                required=param.get("required") is True or where == "path",
                description=param.get("description") if isinstance(param.get("description"), str) else None,
                deprecated=param.get("deprecated") is True,
                schema_node=schema_node,
            )
        return parameters

    # -- request body -----------------------------------------------------
    def _request_body(self, raw: Any, location: str) -> RequestBodyInfo | None:
        if raw is None:
            return None
        body = self._deref(raw, location)
        if not isinstance(body, dict):
            return None
        return RequestBodyInfo(
            required=body.get("required") is True,
            description=body.get("description") if isinstance(body.get("description"), str) else None,
            content=self._content(body.get("content")),
        )

    def _content(self, raw: Any) -> dict[str, SchemaNode | None]:
        content: dict[str, SchemaNode | None] = {}
        if not isinstance(raw, dict):
            return content
        for media_type, media in raw.items():
            if isinstance(media, dict) and "schema" in media:
                content[str(media_type)] = self.schemas.analyse(media["schema"])
            else:
                content[str(media_type)] = None
        return content

    # -- responses --------------------------------------------------------
    def _responses(self, raw: Any, location: str) -> list[ResponseInfo]:
        responses: list[ResponseInfo] = []
        if not isinstance(raw, dict):
            return responses
        for status, raw_response in raw.items():
            loc = f"{location}/{status}"
            if isinstance(status, str) and status.startswith("x-"):
                continue
            response = self._deref(raw_response, loc)
            if not isinstance(response, dict):
                continue
            headers: dict[str, SchemaNode | None] = {}
            if isinstance(response.get("headers"), dict):
                for header_name, raw_header in response["headers"].items():
                    header = self._deref(raw_header, f"{loc}/headers/{header_name}")
                    if isinstance(header, dict) and "schema" in header:
                        headers[str(header_name)] = self.schemas.analyse(header["schema"])
                    else:
                        headers[str(header_name)] = None
            responses.append(
                ResponseInfo(
                    status_code=str(status),
                    description=response.get("description") if isinstance(response.get("description"), str) else None,
                    content=self._content(response.get("content")),
                    headers=headers,
                    links=self._links(response.get("links"), f"{loc}/links"),
                )
            )
        return responses

    def _links(self, raw: Any, location: str) -> list[LinkInfo]:
        links: list[LinkInfo] = []
        if not isinstance(raw, dict):
            return links
        for name, raw_link in raw.items():
            link = self._deref(raw_link, f"{location}/{name}")
            if not isinstance(link, dict):
                continue
            parameters = link.get("parameters")
            links.append(
                LinkInfo(
                    name=str(name),
                    operation_id=link.get("operationId") if isinstance(link.get("operationId"), str) else None,
                    operation_ref=link.get("operationRef") if isinstance(link.get("operationRef"), str) else None,
                    parameters={str(k): str(v) for k, v in parameters.items()} if isinstance(parameters, dict) else {},
                    request_body=link.get("requestBody"),
                    description=link.get("description") if isinstance(link.get("description"), str) else None,
                )
            )
        return links
