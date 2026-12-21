"""Structural validation of an OpenAPI 3.0/3.1 document.

Findings are split into **errors** (fatal) and **warnings** (non-fatal). The
validator never raises on bad input; it reports.
"""
from __future__ import annotations

import logging
import re
from typing import Any

from app.core.config import Settings
from app.models.api_models import (
    ApiMetadata,
    Issue,
    ReferenceStats,
    ServerInfo,
    Severity,
    TagInfo,
    ValidationReport,
    ValidationStatus,
)

from .constants import PARAMETER_LOCATIONS, SUPPORTED_METHODS, classify_path_item_key, escape_pointer_token
from .ref_resolver import RefError, RefResolver

logger = logging.getLogger(__name__)

_VERSION_RE = re.compile(r"^(\d+)\.(\d+)(?:\.(\d+))?")
_TEMPLATE_RE = re.compile(r"\{([^{}/]*)\}")
_SKIP_REF_SCAN_KEYS = {"example", "examples", "default", "enum", "const"}


def build_validation_report(issues: list[Issue], stats: ReferenceStats) -> ValidationReport:
    """Create a report (deduplicated, errors/warnings separated) from raw issues."""
    seen: set[tuple] = set()
    errors: list[Issue] = []
    warnings: list[Issue] = []
    for issue in issues:
        if issue.key() in seen:
            continue
        seen.add(issue.key())
        (errors if issue.severity == Severity.ERROR else warnings).append(issue)
    if errors:
        status = ValidationStatus.INVALID
    elif warnings:
        status = ValidationStatus.VALID_WITH_WARNINGS
    else:
        status = ValidationStatus.VALID
    return ValidationReport(
        status=status,
        is_valid=not errors,
        errors=errors,
        warnings=warnings,
        reference_stats=stats,
    )


class SpecValidator:
    """Validate a parsed specification and extract its descriptive metadata."""

    def __init__(self, spec: Any, settings: Settings) -> None:
        self.spec = spec
        self.settings = settings
        self.issues: list[Issue] = []
        self.ref_stats = ReferenceStats()
        self.metadata = ApiMetadata()
        self._resolver: RefResolver | None = None

    # -- issue helpers ----------------------------------------------------
    def _error(self, code: str, message: str, location: str | None = None) -> None:
        self.issues.append(Issue(severity=Severity.ERROR, code=code, message=message, location=location))

    def _warn(self, code: str, message: str, location: str | None = None) -> None:
        self.issues.append(Issue(severity=Severity.WARNING, code=code, message=message, location=location))

    # -- public API -------------------------------------------------------
    def validate(self) -> ValidationReport:
        if not isinstance(self.spec, dict):
            self._error("ROOT_NOT_OBJECT", "The specification root must be an object.", "#")
            return self._report()

        self._resolver = RefResolver(self.spec)
        version_supported = self._check_version()
        self._extract_metadata()
        if not version_supported:
            return self._report()

        self._check_components()
        self._check_paths()
        self._check_references()
        if "webhooks" in self.spec:
            self._warn("WEBHOOKS_IGNORED", "'webhooks' are not analysed by this module.", "#/webhooks")
        return self._report()

    def _report(self) -> ValidationReport:
        return build_validation_report(self.issues, self.ref_stats)

    # -- version ----------------------------------------------------------
    def _check_version(self) -> bool:
        spec = self.spec
        if "openapi" not in spec:
            if "swagger" in spec:
                self._error(
                    "UNSUPPORTED_VERSION",
                    f"Swagger/OpenAPI 2.0 documents (swagger: {spec.get('swagger')!r}) are not supported; "
                    "convert the document to OpenAPI 3.x first.",
                    "#/swagger",
                )
            else:
                self._error("MISSING_OPENAPI", "The required 'openapi' version field is missing.", "#/openapi")
            return False

        raw = spec["openapi"]
        if not isinstance(raw, str):
            self._warn(
                "OPENAPI_VERSION_NOT_STRING",
                f"'openapi' should be a string, found {type(raw).__name__}; quote the value in YAML.",
                "#/openapi",
            )
        version = str(raw)
        match = _VERSION_RE.match(version)
        if not match:
            self._error("INVALID_OPENAPI_VERSION", f"'{version}' is not a valid OpenAPI version.", "#/openapi")
            return False
        major_minor = f"{match.group(1)}.{match.group(2)}"
        self.metadata.openapi_version = version
        if major_minor not in self.settings.supported_openapi_versions:
            supported = ", ".join(f"{v}.x" for v in self.settings.supported_openapi_versions)
            self._error(
                "UNSUPPORTED_VERSION",
                f"OpenAPI version {version} is not supported (supported: {supported}).",
                "#/openapi",
            )
            return False
        return True

    # -- metadata ---------------------------------------------------------
    def _extract_metadata(self) -> None:
        spec = self.spec
        meta = self.metadata

        info = spec.get("info")
        if not isinstance(info, dict):
            self._error("MISSING_INFO", "The required 'info' object is missing or invalid.", "#/info")
        else:
            title = info.get("title")
            if isinstance(title, str) and title.strip():
                meta.title = title
            else:
                self._error("MISSING_INFO_TITLE", "'info.title' is required.", "#/info/title")
            version = info.get("version")
            if version is None or version == "":
                self._error("MISSING_INFO_VERSION", "'info.version' is required.", "#/info/version")
            else:
                if not isinstance(version, str):
                    self._warn(
                        "INFO_VERSION_NOT_STRING",
                        f"'info.version' should be a string; {version!r} was converted to text.",
                        "#/info/version",
                    )
                meta.version = str(version)
            if isinstance(info.get("description"), str):
                meta.description = info["description"]

        servers = spec.get("servers")
        if servers is not None:
            if not isinstance(servers, list):
                self._warn("INVALID_SERVERS", "'servers' should be a list.", "#/servers")
            else:
                for index, server in enumerate(servers):
                    if isinstance(server, dict) and isinstance(server.get("url"), str):
                        meta.servers.append(ServerInfo(url=server["url"], description=server.get("description")))
                    else:
                        self._warn("INVALID_SERVER", "Server entry has no 'url'.", f"#/servers/{index}")

        tags = spec.get("tags")
        if isinstance(tags, list):
            for index, tag in enumerate(tags):
                if isinstance(tag, dict) and isinstance(tag.get("name"), str):
                    meta.tags.append(TagInfo(name=tag["name"], description=tag.get("description")))
                else:
                    self._warn("INVALID_TAG", "Tag entry has no 'name'.", f"#/tags/{index}")

        components = spec.get("components")
        if isinstance(components, dict) and isinstance(components.get("securitySchemes"), dict):
            meta.security_scheme_names = [str(k) for k in components["securitySchemes"]]

    # -- components -------------------------------------------------------
    def _check_components(self) -> None:
        components = self.spec.get("components")
        if components is None:
            return
        if not isinstance(components, dict):
            self._error("INVALID_COMPONENTS", "'components' must be an object.", "#/components")
            return
        for section in ("schemas", "parameters", "requestBodies", "responses", "securitySchemes", "links"):
            value = components.get(section)
            if value is not None and not isinstance(value, dict):
                self._error("INVALID_COMPONENTS", f"'components.{section}' must be an object.", f"#/components/{section}")

    # -- paths ------------------------------------------------------------
    def _check_paths(self) -> None:
        paths = self.spec.get("paths")
        if paths is None:
            self._error("MISSING_PATHS", "The 'paths' object is missing; there is nothing to analyse.", "#/paths")
            return
        if not isinstance(paths, dict):
            self._error("INVALID_PATHS", "'paths' must be an object.", "#/paths")
            return
        if not paths:
            self._warn("EMPTY_PATHS", "'paths' is empty; the API defines no operations.", "#/paths")
            return

        operation_ids: dict[str, str] = {}
        for path, raw_item in paths.items():
            if isinstance(path, str) and path.startswith("x-"):
                continue
            location = f"#/paths/{escape_pointer_token(str(path))}"
            if not isinstance(path, str) or not path.startswith("/"):
                self._error("INVALID_PATH", f"Path '{path}' must be a string starting with '/'.", location)
                continue
            if path.count("{") != path.count("}") or any(not m.group(1).strip() for m in _TEMPLATE_RE.finditer(path)):
                self._error("INVALID_PATH_TEMPLATE", f"Path '{path}' has an invalid template expression.", location)

            item = self._deref(raw_item, location)
            if item is None:
                continue
            if not isinstance(item, dict):
                self._error("INVALID_PATH_ITEM", f"Path item for '{path}' must be an object.", location)
                continue
            self._check_path_item(path, item, location, operation_ids)

    def _check_path_item(self, path: str, item: dict, location: str, operation_ids: dict[str, str]) -> None:
        path_params = self._check_parameters(item.get("parameters"), f"{location}/parameters")
        operations = 0
        for key, op in item.items():
            kind = classify_path_item_key(key)
            if kind == "method":
                operations += 1
                self._check_operation(path, key, op, f"{location}/{key}", path_params, operation_ids)
            elif kind == "unsupported_method":
                self._warn("UNSUPPORTED_METHOD", f"HTTP method '{key}' on '{path}' is not supported and is skipped.", f"{location}/{key}")
            elif kind == "unknown":
                if isinstance(key, str) and key.lower() in SUPPORTED_METHODS:
                    self._warn("METHOD_NOT_LOWERCASE", f"Operation key '{key}' must be lowercase; it is skipped.", f"{location}/{key}")
                else:
                    self._warn("UNKNOWN_PATH_ITEM_KEY", f"Unknown key '{key}' in path item '{path}'.", f"{location}/{key}")
        if operations == 0:
            self._warn("EMPTY_PATH_ITEM", f"Path '{path}' defines no supported operations.", location)

    def _check_operation(
        self,
        path: str,
        method: str,
        op: Any,
        location: str,
        path_level_params: list[dict],
        operation_ids: dict[str, str],
    ) -> None:
        if not isinstance(op, dict):
            self._error("INVALID_OPERATION", f"{method.upper()} {path} must be an object.", location)
            return

        if "responses" not in op:
            self._warn("MISSING_RESPONSES", f"{method.upper()} {path} defines no 'responses'.", f"{location}/responses")
        elif not isinstance(op["responses"], dict) or not op["responses"]:
            self._warn("INVALID_RESPONSES", f"{method.upper()} {path} has empty or invalid 'responses'.", f"{location}/responses")

        op_id = op.get("operationId")
        if op_id is None:
            self._warn("MISSING_OPERATION_ID", f"{method.upper()} {path} has no operationId; one will be generated.", location)
        elif not isinstance(op_id, str) or not op_id:
            self._error("INVALID_OPERATION_ID", f"operationId of {method.upper()} {path} must be a non-empty string.", f"{location}/operationId")
        elif op_id in operation_ids:
            self._warn(
                "DUPLICATE_OPERATION_ID",
                f"operationId '{op_id}' is used by {operation_ids[op_id]} and {method.upper()} {path}.",
                f"{location}/operationId",
            )
        else:
            operation_ids[op_id] = f"{method.upper()} {path}"

        if "requestBody" in op:
            body = self._deref(op["requestBody"], f"{location}/requestBody")
            if body is not None and not isinstance(body, dict):
                self._error("INVALID_REQUEST_BODY", f"requestBody of {method.upper()} {path} must be an object.", f"{location}/requestBody")

        op_params = self._check_parameters(op.get("parameters"), f"{location}/parameters")
        declared = {(p.get("name")) for p in path_level_params + op_params if p.get("in") == "path"}
        in_template = {m.group(1) for m in _TEMPLATE_RE.finditer(path)}
        for name in sorted(in_template - declared):
            self._warn("PATH_PARAM_NOT_DECLARED", f"Path parameter '{name}' of {method.upper()} {path} is not declared.", location)
        for name in sorted(n for n in declared - in_template if isinstance(n, str)):
            self._warn("PATH_PARAM_NOT_IN_TEMPLATE", f"Path parameter '{name}' does not appear in '{path}'.", location)

    def _check_parameters(self, params: Any, location: str) -> list[dict]:
        """Validate a parameter list; return the successfully resolved parameter objects."""
        if params is None:
            return []
        if not isinstance(params, list):
            self._error("INVALID_PARAMETERS", "'parameters' must be a list.", location)
            return []
        resolved: list[dict] = []
        for index, raw in enumerate(params):
            loc = f"{location}/{index}"
            param = self._deref(raw, loc)
            if param is None:
                continue
            if not isinstance(param, dict):
                self._error("INVALID_PARAMETER", "A parameter must be an object.", loc)
                continue
            name, where = param.get("name"), param.get("in")
            if not isinstance(name, str) or not name:
                self._error("INVALID_PARAMETER", "Parameter has no 'name'.", loc)
                continue
            if where not in PARAMETER_LOCATIONS:
                self._error("INVALID_PARAMETER", f"Parameter '{name}' has invalid 'in' value {where!r}.", loc)
                continue
            if where == "path" and param.get("required") is not True:
                self._warn("PATH_PARAM_NOT_REQUIRED", f"Path parameter '{name}' must have required: true.", loc)
            resolved.append(param)
        return resolved

    def _deref(self, obj: Any, location: str) -> Any:
        """Dereference ``obj`` quietly; unresolved refs are reported by the reference scan."""
        if self._resolver is None:
            return obj
        try:
            target, _ = self._resolver.deref(obj)
            return target
        except RefError:
            return None

    # -- reference scan ---------------------------------------------------
    def _check_references(self) -> None:
        assert self._resolver is not None
        visited: set[int] = set()
        stack: list[tuple[Any, str]] = [(self.spec, "#")]
        while stack:
            node, pointer = stack.pop()
            if isinstance(node, (dict, list)):
                if id(node) in visited:
                    continue
                visited.add(id(node))
            if isinstance(node, dict):
                ref = node.get("$ref")
                if isinstance(ref, str):
                    self._check_one_reference(ref, pointer)
                for key, value in node.items():
                    if key in _SKIP_REF_SCAN_KEYS:
                        continue
                    stack.append((value, f"{pointer}/{escape_pointer_token(str(key))}"))
            elif isinstance(node, list):
                for index, value in enumerate(node):
                    stack.append((value, f"{pointer}/{index}"))

    def _check_one_reference(self, ref: str, pointer: str) -> None:
        assert self._resolver is not None
        self.ref_stats.total += 1
        if not ref.startswith("#"):
            self.ref_stats.external += 1
            self._warn(
                "EXTERNAL_REF",
                f"External reference '{ref}' is not supported and is left unresolved.",
                pointer,
            )
            return
        try:
            self._resolver.deref({"$ref": ref})
        except RefError as exc:
            self.ref_stats.unresolved += 1
            code = "CIRCULAR_REF_ALIAS" if "circular" in exc.reason else "UNRESOLVED_REF"
            self._error(code, f"Reference '{ref}' cannot be resolved: {exc.reason}.", pointer)
        else:
            self.ref_stats.resolved += 1


def validate_spec(spec: Any, settings: Settings) -> tuple[ValidationReport, ApiMetadata]:
    """Convenience wrapper returning the report and the extracted metadata."""
    validator = SpecValidator(spec, settings)
    report = validator.validate()
    return report, validator.metadata
