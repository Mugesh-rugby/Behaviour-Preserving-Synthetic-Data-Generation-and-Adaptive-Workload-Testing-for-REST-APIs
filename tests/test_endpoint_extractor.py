"""Tests for app.module1_spec_analyser.endpoint_extractor.

Covers scenario 8 (multiple HTTP methods) and "do not silently skip" behaviour.
"""
from __future__ import annotations

from app.module1_spec_analyser.endpoint_extractor import EndpointExtractor, generate_operation_id
from app.module1_spec_analyser.ref_resolver import RefResolver
from app.module1_spec_analyser.schema_analyser import SchemaAnalyser
from app.module1_spec_analyser.security_analyser import SecurityAnalyser


def _extract(spec: dict):  # type: ignore[no-untyped-def]
    resolver = RefResolver(spec)
    schemas = SchemaAnalyser(resolver)
    security = SecurityAnalyser(spec, resolver)
    return EndpointExtractor(spec, resolver, schemas, security).extract()


def test_extracts_all_endpoints(ecommerce_spec: dict) -> None:
    result = _extract(ecommerce_spec)
    assert len(result.endpoints) == 11
    assert not result.issues
    keys = {e.operation_key for e in result.endpoints}
    assert "POST /orders" in keys and "GET /orders/{order_id}" in keys and "PUT /orders/{order_id}" in keys


def test_multiple_methods_on_one_path(ecommerce_spec: dict) -> None:
    result = _extract(ecommerce_spec)
    methods = {e.method for e in result.endpoints if e.path == "/orders"}
    assert methods == {"GET", "POST"}


def test_path_level_parameters_inherited_and_overridable() -> None:
    spec = {
        "openapi": "3.0.3", "info": {"title": "x", "version": "1"},
        "paths": {"/items/{id}": {
            "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}],
            "get": {"operationId": "getItem", "responses": {"200": {"description": "ok"}}},
            "delete": {
                "operationId": "deleteItem",
                "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "integer"}}],
                "responses": {"200": {"description": "ok"}},
            },
        }},
    }
    result = _extract(spec)
    get_ep = next(e for e in result.endpoints if e.operation_id == "getItem")
    delete_ep = next(e for e in result.endpoints if e.operation_id == "deleteItem")
    assert get_ep.parameters[0].schema_node.type == "string"
    assert delete_ep.parameters[0].schema_node.type == "integer"  # operation-level override


def test_missing_operation_id_is_generated() -> None:
    spec = {
        "openapi": "3.0.3", "info": {"title": "x", "version": "1"},
        "paths": {"/orders/{order_id}/items": {"get": {"responses": {"200": {"description": "ok"}}}}},
    }
    result = _extract(spec)
    ep = result.endpoints[0]
    assert ep.operation_id_generated
    assert ep.operation_id == generate_operation_id("GET", "/orders/{order_id}/items")
    assert ep.operation_id == "get_orders_order_id_items"


def test_unsupported_method_reported_not_skipped_silently() -> None:
    spec = {
        "openapi": "3.0.3", "info": {"title": "x", "version": "1"},
        "paths": {"/a": {"trace": {"operationId": "t", "responses": {"200": {"description": "ok"}}}}},
    }
    result = _extract(spec)
    assert not result.endpoints
    assert any(i.code == "OPERATION_SKIPPED" for i in result.issues)


def test_malformed_operation_reported_not_skipped_silently() -> None:
    spec = {"openapi": "3.0.3", "info": {"title": "x", "version": "1"}, "paths": {"/a": {"get": "oops"}}}
    result = _extract(spec)
    assert not result.endpoints
    assert any(i.code == "OPERATION_SKIPPED" for i in result.issues)


def test_tags_and_deprecated_flag_extracted() -> None:
    spec = {
        "openapi": "3.0.3", "info": {"title": "x", "version": "1"},
        "paths": {"/a": {"get": {"operationId": "a", "tags": ["x", "y"], "deprecated": True,
                                  "responses": {"200": {"description": "ok"}}}}},
    }
    ep = _extract(spec).endpoints[0]
    assert ep.tags == ["x", "y"]
    assert ep.deprecated is True
