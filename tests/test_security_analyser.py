"""Tests for app.module1_spec_analyser.security_analyser.

Covers scenarios 10-11 (bearer authentication, API key authentication) and
inherited/overridden/disabled security resolution.
"""
from __future__ import annotations

from app.module1_spec_analyser.ref_resolver import RefResolver
from app.module1_spec_analyser.security_analyser import SecurityAnalyser


def _analyser(spec: dict) -> SecurityAnalyser:
    return SecurityAnalyser(spec, RefResolver(spec))


def test_bearer_scheme_parsed(ecommerce_spec: dict) -> None:
    analyser = _analyser(ecommerce_spec)
    bearer = analyser.schemes["bearerAuth"]
    assert bearer.type == "http"
    assert bearer.category == "http_bearer"
    assert bearer.bearer_format == "JWT"


def test_api_key_scheme_parsed(ecommerce_spec: dict) -> None:
    analyser = _analyser(ecommerce_spec)
    api_key = analyser.schemes["apiKeyAuth"]
    assert api_key.category == "api_key"
    assert api_key.api_key_in == "header"
    assert api_key.api_key_name == "X-API-Key"


def test_operation_inherits_global_security(ecommerce_spec: dict) -> None:
    analyser = _analyser(ecommerce_spec)
    op = ecommerce_spec["paths"]["/cart/items"]["post"]
    sec = analyser.resolve_operation(op)
    assert sec.mode == "inherited"
    assert sec.auth_required is True
    assert sec.scheme_categories == ["http_bearer"]


def test_operation_overrides_security(ecommerce_spec: dict) -> None:
    analyser = _analyser(ecommerce_spec)
    op = ecommerce_spec["paths"]["/products"]["get"]
    sec = analyser.resolve_operation(op)
    assert sec.mode == "overridden"
    assert sec.scheme_categories == ["api_key"]


def test_operation_disables_security(ecommerce_spec: dict) -> None:
    analyser = _analyser(ecommerce_spec)
    op = ecommerce_spec["paths"]["/users"]["post"]
    sec = analyser.resolve_operation(op)
    assert sec.mode == "disabled"
    assert sec.auth_required is False


def test_no_security_anywhere_is_none() -> None:
    spec = {"paths": {"/a": {"get": {"responses": {}}}}}
    analyser = _analyser(spec)
    sec = analyser.resolve_operation(spec["paths"]["/a"]["get"])
    assert sec.mode == "none"
    assert sec.auth_required is False


def test_oauth2_flows_parsed() -> None:
    spec = {"components": {"securitySchemes": {"oauth": {
        "type": "oauth2",
        "flows": {"authorizationCode": {
            "authorizationUrl": "https://auth.example.com/authorize",
            "tokenUrl": "https://auth.example.com/token",
            "scopes": {"read": "Read access", "write": "Write access"},
        }},
    }}}}
    analyser = _analyser(spec)
    flow = analyser.schemes["oauth"].oauth_flows["authorizationCode"]
    assert flow["tokenUrl"] == "https://auth.example.com/token"
    assert flow["scopes"] == ["read", "write"]


def test_openid_connect_parsed() -> None:
    spec = {"components": {"securitySchemes": {"oidc": {
        "type": "openIdConnect", "openIdConnectUrl": "https://id.example.com/.well-known/openid-configuration",
    }}}}
    analyser = _analyser(spec)
    assert analyser.schemes["oidc"].category == "openid_connect"


def test_undefined_scheme_in_requirement_warns() -> None:
    spec = {"security": [{"missing": []}]}
    analyser = _analyser(spec)
    assert any(i.code == "UNDEFINED_SECURITY_SCHEME" for i in analyser.issues)


def test_anonymous_allowed_via_empty_requirement_alternative() -> None:
    spec = {
        "components": {"securitySchemes": {"bearerAuth": {"type": "http", "scheme": "bearer"}}},
        "security": [{"bearerAuth": []}, {}],
    }
    analyser = _analyser(spec)
    sec = analyser.resolve_operation({})
    assert sec.allows_anonymous is True
    assert sec.auth_required is False
