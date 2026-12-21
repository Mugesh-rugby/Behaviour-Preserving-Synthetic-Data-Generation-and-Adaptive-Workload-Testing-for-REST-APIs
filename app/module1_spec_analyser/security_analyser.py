"""Authentication analysis.

Reads ``components.securitySchemes`` and the global/operation ``security``
requirements and determines, per operation, whether security is *inherited*
from the global declaration, *overridden*, *disabled* (``security: []``) or
*none* (nothing declared anywhere).

Only declared metadata is read. Credentials are never requested or stored.
"""
from __future__ import annotations

import logging
from typing import Any

from app.models.api_models import Issue, OperationSecurity, SecuritySchemeInfo, Severity

from .ref_resolver import RefError, RefResolver

logger = logging.getLogger(__name__)


def _category(scheme_type: str, http_scheme: str | None) -> str:
    if scheme_type == "http":
        scheme = (http_scheme or "").lower()
        if scheme == "bearer":
            return "http_bearer"
        if scheme == "basic":
            return "http_basic"
        return "http_other"
    return {
        "apiKey": "api_key",
        "oauth2": "oauth2",
        "openIdConnect": "openid_connect",
        "mutualTLS": "mutual_tls",
    }.get(scheme_type, "unknown")


class SecurityAnalyser:
    """Analyse declared security schemes and per-operation security."""

    def __init__(self, spec: dict, resolver: RefResolver) -> None:
        self.spec = spec
        self.resolver = resolver
        self.issues: list[Issue] = []
        self.schemes: dict[str, SecuritySchemeInfo] = {}
        self.global_security: list[dict[str, list[str]]] = []
        self._parse_schemes()
        self._parse_global_security()

    def _warn(self, code: str, message: str, location: str | None = None) -> None:
        self.issues.append(Issue(severity=Severity.WARNING, code=code, message=message, location=location))

    # -- schemes ----------------------------------------------------------
    def _parse_schemes(self) -> None:
        components = self.spec.get("components")
        raw_schemes = components.get("securitySchemes") if isinstance(components, dict) else None
        if not isinstance(raw_schemes, dict):
            return
        for name, raw in raw_schemes.items():
            location = f"#/components/securitySchemes/{name}"
            try:
                definition, _ = self.resolver.deref(raw)
            except RefError:
                continue  # reported by the validator
            if not isinstance(definition, dict) or not isinstance(definition.get("type"), str):
                self._warn("INVALID_SECURITY_SCHEME", f"Security scheme '{name}' has no valid 'type'.", location)
                continue
            scheme_type = definition["type"]
            category = _category(scheme_type, definition.get("scheme"))
            if category == "unknown":
                self._warn("UNKNOWN_SECURITY_SCHEME_TYPE", f"Security scheme '{name}' has unknown type '{scheme_type}'.", location)
            if scheme_type == "apiKey" and definition.get("in") not in {"query", "header", "cookie"}:
                self._warn("INVALID_API_KEY_SCHEME", f"apiKey scheme '{name}' needs 'in' (query, header or cookie).", location)

            flows: dict[str, dict[str, Any]] = {}
            if scheme_type == "oauth2" and isinstance(definition.get("flows"), dict):
                for flow_name, flow in definition["flows"].items():
                    if isinstance(flow, dict):
                        scopes = flow.get("scopes")
                        flows[str(flow_name)] = {
                            "authorizationUrl": flow.get("authorizationUrl"),
                            "tokenUrl": flow.get("tokenUrl"),
                            "refreshUrl": flow.get("refreshUrl"),
                            "scopes": sorted(scopes) if isinstance(scopes, dict) else [],
                        }
            self.schemes[str(name)] = SecuritySchemeInfo(
                name=str(name),
                type=scheme_type,
                category=category,
                scheme=definition.get("scheme") if isinstance(definition.get("scheme"), str) else None,
                bearer_format=definition.get("bearerFormat") if isinstance(definition.get("bearerFormat"), str) else None,
                api_key_in=definition.get("in") if scheme_type == "apiKey" else None,
                api_key_name=definition.get("name") if scheme_type == "apiKey" else None,
                oauth_flows=flows,
                openid_connect_url=definition.get("openIdConnectUrl") if scheme_type == "openIdConnect" else None,
                description=definition.get("description") if isinstance(definition.get("description"), str) else None,
            )

    # -- requirements -----------------------------------------------------
    def _normalise(self, raw: Any, location: str) -> list[dict[str, list[str]]] | None:
        if not isinstance(raw, list):
            self._warn("INVALID_SECURITY", "'security' must be a list of requirement objects.", location)
            return None
        requirements: list[dict[str, list[str]]] = []
        for index, entry in enumerate(raw):
            if not isinstance(entry, dict):
                self._warn("INVALID_SECURITY", "A security requirement must be an object.", f"{location}/{index}")
                continue
            requirement: dict[str, list[str]] = {}
            for scheme_name, scopes in entry.items():
                requirement[str(scheme_name)] = [str(s) for s in scopes] if isinstance(scopes, list) else []
                if str(scheme_name) not in self.schemes:
                    self._warn(
                        "UNDEFINED_SECURITY_SCHEME",
                        f"Security requirement refers to '{scheme_name}', which is not defined in components.securitySchemes.",
                        f"{location}/{index}",
                    )
            requirements.append(requirement)
        return requirements

    def _parse_global_security(self) -> None:
        if "security" not in self.spec:
            return
        parsed = self._normalise(self.spec["security"], "#/security")
        self.global_security = parsed or []

    def resolve_operation(self, op: dict, location: str = "#") -> OperationSecurity:
        """Determine the effective security of one operation."""
        if "security" in op:
            parsed = self._normalise(op["security"], f"{location}/security")
            if parsed is None:
                return self._build("inherited", self.global_security)
            if parsed == []:
                return OperationSecurity(mode="disabled", auth_required=False)
            return self._build("overridden", parsed)
        if self.global_security:
            return self._build("inherited", self.global_security)
        return OperationSecurity(mode="none", auth_required=False)

    def _build(self, mode: str, requirements: list[dict[str, list[str]]]) -> OperationSecurity:
        allows_anonymous = any(not req for req in requirements)
        names: list[str] = []
        for req in requirements:
            for name in req:
                if name not in names:
                    names.append(name)
        categories = sorted({self.schemes[n].category for n in names if n in self.schemes})
        return OperationSecurity(
            mode=mode,  # type: ignore[arg-type]
            auth_required=bool(requirements) and not allows_anonymous,
            allows_anonymous=allows_anonymous,
            requirements=requirements,
            schemes_used=names,
            scheme_categories=categories,
        )
