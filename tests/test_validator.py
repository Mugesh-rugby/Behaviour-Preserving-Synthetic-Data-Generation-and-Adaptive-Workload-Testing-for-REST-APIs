"""Tests for app.module1_spec_analyser.validator.

Covers scenarios 5-6 (unsupported version, missing paths) and general
error/warning separation.
"""
from __future__ import annotations

from app.core.config import Settings
from app.module1_spec_analyser.validator import validate_spec


def _codes(issues) -> set[str]:  # type: ignore[no-untyped-def]
    return {i.code for i in issues}


def test_valid_spec_has_no_errors(ecommerce_spec: dict, settings: Settings) -> None:
    report, metadata = validate_spec(ecommerce_spec, settings)
    assert report.is_valid
    assert report.errors == []
    assert metadata.title == "Sample E-Commerce API"
    assert metadata.openapi_version == "3.0.3"
    assert {s.name for s in [] } == set()  # metadata object itself tested below
    assert metadata.security_scheme_names == ["bearerAuth", "apiKeyAuth"]


def test_missing_openapi_field_is_fatal(settings: Settings) -> None:
    report, _ = validate_spec({"info": {"title": "x", "version": "1"}, "paths": {}}, settings)
    assert not report.is_valid
    assert "MISSING_OPENAPI" in _codes(report.errors)


def test_swagger_2_is_explicitly_rejected(settings: Settings) -> None:
    report, _ = validate_spec({"swagger": "2.0", "info": {}, "paths": {}}, settings)
    assert "UNSUPPORTED_VERSION" in _codes(report.errors)


def test_unsupported_openapi_version(settings: Settings) -> None:
    report, _ = validate_spec({"openapi": "2.0", "info": {"title": "x", "version": "1"}, "paths": {}}, settings)
    assert "UNSUPPORTED_VERSION" in _codes(report.errors)


def test_invalid_version_string(settings: Settings) -> None:
    report, _ = validate_spec({"openapi": "not-a-version", "info": {}, "paths": {}}, settings)
    assert "INVALID_OPENAPI_VERSION" in _codes(report.errors)


def test_missing_paths_is_fatal(settings: Settings) -> None:
    report, _ = validate_spec({"openapi": "3.0.3", "info": {"title": "x", "version": "1"}}, settings)
    assert "MISSING_PATHS" in _codes(report.errors)


def test_empty_paths_is_a_warning_not_an_error(settings: Settings) -> None:
    report, _ = validate_spec({"openapi": "3.0.3", "info": {"title": "x", "version": "1"}, "paths": {}}, settings)
    assert report.is_valid
    assert "EMPTY_PATHS" in _codes(report.warnings)


def test_missing_info_title_and_version(settings: Settings) -> None:
    report, _ = validate_spec({"openapi": "3.0.3", "info": {}, "paths": {}}, settings)
    assert "MISSING_INFO_TITLE" in _codes(report.errors)
    assert "MISSING_INFO_VERSION" in _codes(report.errors)


def test_root_not_object(settings: Settings) -> None:
    report, _ = validate_spec(["not", "a", "mapping"], settings)
    assert "ROOT_NOT_OBJECT" in _codes(report.errors)


def test_invalid_path_definition(settings: Settings) -> None:
    spec = {"openapi": "3.0.3", "info": {"title": "x", "version": "1"},
            "paths": {"no-leading-slash": {"get": {"responses": {"200": {"description": "ok"}}}}}}
    report, _ = validate_spec(spec, settings)
    assert "INVALID_PATH" in _codes(report.errors)


def test_invalid_operation_definition(settings: Settings) -> None:
    spec = {"openapi": "3.0.3", "info": {"title": "x", "version": "1"}, "paths": {"/a": {"get": "not-an-object"}}}
    report, _ = validate_spec(spec, settings)
    assert "INVALID_OPERATION" in _codes(report.errors)


def test_duplicate_operation_ids_and_missing_path_param(invalid_yaml_bytes: bytes, settings: Settings) -> None:
    import yaml

    spec = yaml.safe_load(invalid_yaml_bytes)
    report, _ = validate_spec(spec, settings)
    assert "MISSING_INFO_TITLE" in _codes(report.errors)
    assert "UNRESOLVED_REF" in _codes(report.errors)
    assert "DUPLICATE_OPERATION_ID" in _codes(report.warnings)
    assert "PATH_PARAM_NOT_DECLARED" in _codes(report.warnings)
    assert "PATH_PARAM_NOT_REQUIRED" in _codes(report.warnings)
    assert "UNKNOWN_PATH_ITEM_KEY" in _codes(report.warnings)
    # errors and warnings must never overlap
    assert _codes(report.errors) & _codes(report.warnings) == set()


def test_unresolved_reference_is_an_error(settings: Settings) -> None:
    spec = {
        "openapi": "3.0.3", "info": {"title": "x", "version": "1"},
        "paths": {"/a": {"get": {"operationId": "a", "responses": {
            "200": {"description": "ok", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Missing"}}}}
        }}}},
    }
    report, _ = validate_spec(spec, settings)
    assert "UNRESOLVED_REF" in _codes(report.errors)
    assert report.reference_stats.unresolved == 1


def test_external_reference_is_a_warning(settings: Settings) -> None:
    spec = {
        "openapi": "3.0.3", "info": {"title": "x", "version": "1"},
        "paths": {"/a": {"get": {"operationId": "a", "responses": {
            "200": {"description": "ok", "content": {"application/json": {"schema": {"$ref": "other.yaml#/Thing"}}}}
        }}}},
    }
    report, _ = validate_spec(spec, settings)
    assert "EXTERNAL_REF" in _codes(report.warnings)
    assert report.reference_stats.external == 1


def test_undeclared_security_scheme_is_a_warning(settings: Settings) -> None:
    """UNDEFINED_SECURITY_SCHEME is raised by the security analyser during full
    analysis (see test_security_analyser.py for the unit-level check); the bare
    structural validator does not itself interpret 'security' requirements."""
    from app.module1_spec_analyser.pipeline import analyse_spec

    spec = {
        "openapi": "3.0.3", "info": {"title": "x", "version": "1"}, "security": [{"ghost": []}],
        "paths": {"/a": {"get": {"operationId": "a", "responses": {"200": {"description": "ok"}}}}},
    }
    result = analyse_spec(spec, settings)
    assert "UNDEFINED_SECURITY_SCHEME" in _codes(result.validation.warnings)


def test_servers_and_tags_extracted(ecommerce_spec: dict, settings: Settings) -> None:
    _, metadata = validate_spec(ecommerce_spec, settings)
    assert [s.url for s in metadata.servers] == [
        "https://api.shop.example.com/v1", "https://staging.shop.example.com/v1"
    ]
    assert {t.name for t in metadata.tags} == {"users", "products", "cart", "orders", "system"}
