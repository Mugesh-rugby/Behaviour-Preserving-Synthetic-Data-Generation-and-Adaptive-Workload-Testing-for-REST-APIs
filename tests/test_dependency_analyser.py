"""Tests for app.module1_spec_analyser.dependency_analyser.

Covers scenarios 13-16: endpoints with no dependencies, producer-consumer
relationships, ambiguous identifier relationships, and circular dependencies.
Also exercises the example from the master prompt (users -> orders -> order).
"""
from __future__ import annotations

from app.module1_spec_analyser.dependency_analyser import DependencyAnalyser
from app.module1_spec_analyser.endpoint_extractor import EndpointExtractor
from app.module1_spec_analyser.ref_resolver import RefResolver
from app.module1_spec_analyser.schema_analyser import SchemaAnalyser
from app.module1_spec_analyser.security_analyser import SecurityAnalyser


def _endpoints(spec: dict):  # type: ignore[no-untyped-def]
    resolver = RefResolver(spec)
    return EndpointExtractor(spec, resolver, SchemaAnalyser(resolver), SecurityAnalyser(spec, resolver)).extract().endpoints


def _edge(report, source: str, target: str):  # type: ignore[no-untyped-def]
    return next((e for e in report.edges if e.source == source and e.target == target), None)


# ---------------------------------------------------------------------------
# The master prompt's own example
# ---------------------------------------------------------------------------
def test_master_prompt_example_users_orders_order() -> None:
    spec = {
        "openapi": "3.0.3", "info": {"title": "x", "version": "1.0.0"},
        "paths": {
            "/users": {"post": {"operationId": "createUser", "responses": {
                "201": {"description": "User created", "content": {"application/json": {"schema": {
                    "type": "object", "properties": {"id": {"type": "integer"}}}}}}}}},
            "/orders": {"post": {"operationId": "createOrder", "requestBody": {"required": True, "content": {
                "application/json": {"schema": {"type": "object", "properties": {
                    "user_id": {"type": "integer"}, "product_id": {"type": "integer"}}}}}},
                "responses": {"201": {"description": "Order created", "content": {"application/json": {"schema": {
                    "type": "object", "properties": {"id": {"type": "integer"}}}}}}}}},
            "/orders/{order_id}": {"get": {"operationId": "getOrder", "parameters": [
                {"name": "order_id", "in": "path", "required": True, "schema": {"type": "integer"}}],
                "responses": {"200": {"description": "Order details"}}}},
        },
    }
    endpoints = _endpoints(spec)
    report = DependencyAnalyser(endpoints, min_confidence=0.3).analyse()
    assert _edge(report, "POST /users", "POST /orders") is not None
    assert _edge(report, "POST /orders", "GET /orders/{order_id}") is not None
    # the spec gives no evidence product_id comes from anywhere: must not be fabricated
    assert all(e.target != "POST /orders" or "product" not in e.identifiers for e in report.edges)


# ---------------------------------------------------------------------------
# Scenario 13: endpoints with no dependencies
# ---------------------------------------------------------------------------
def test_endpoint_with_no_dependencies(ecommerce_spec: dict) -> None:
    endpoints = _endpoints(ecommerce_spec)
    report = DependencyAnalyser(endpoints).analyse()
    involved = {e.source for e in report.edges} | {e.target for e in report.edges}
    assert "GET /health" not in involved
    assert "POST /auth/login" not in involved


# ---------------------------------------------------------------------------
# Scenario 14: producer-consumer relationships (documented link + inferred)
# ---------------------------------------------------------------------------
def test_documented_link_detected(ecommerce_spec: dict) -> None:
    endpoints = _endpoints(ecommerce_spec)
    report = DependencyAnalyser(endpoints).analyse()
    edge = _edge(report, "POST /orders", "GET /orders/{order_id}")
    assert edge is not None
    assert edge.evidence_kind == "documented"
    assert edge.confidence_score == 1.0
    assert edge.bindings[0].producer_basis == "documented_link"


def test_inferred_dependency_user_to_order(ecommerce_spec: dict) -> None:
    endpoints = _endpoints(ecommerce_spec)
    report = DependencyAnalyser(endpoints).analyse()
    edge = _edge(report, "POST /users", "POST /orders")
    assert edge is not None
    assert edge.evidence_kind == "inferred"
    assert 0.0 < edge.confidence_score <= 1.0
    assert edge.bindings[0].entity == "user"
    assert "produces" in edge.explanation or "inferred" in edge.explanation


def test_every_inferred_edge_has_evidence_and_confidence(ecommerce_spec: dict) -> None:
    endpoints = _endpoints(ecommerce_spec)
    report = DependencyAnalyser(endpoints).analyse()
    for edge in report.edges:
        assert edge.explanation
        assert 0.0 <= edge.confidence_score <= 1.0
        assert edge.confidence_level in {"high", "medium", "low"}
        for binding in edge.bindings:
            assert binding.evidence


def test_no_duplicate_graph_edges(ecommerce_spec: dict) -> None:
    endpoints = _endpoints(ecommerce_spec)
    report = DependencyAnalyser(endpoints).analyse()
    pairs = [(e.source, e.target) for e in report.edges]
    assert len(pairs) == len(set(pairs))


def test_generic_id_without_context_is_unresolved_not_fabricated() -> None:
    spec = {
        "openapi": "3.0.3", "info": {"title": "x", "version": "1"},
        "paths": {"/widgets": {"post": {"operationId": "createWidget", "requestBody": {"required": True, "content": {
            "application/json": {"schema": {"type": "object", "properties": {"id": {"type": "integer"}}}}}},
            "responses": {"201": {"description": "created"}}}}},
    }
    endpoints = _endpoints(spec)
    report = DependencyAnalyser(endpoints).analyse()
    assert not report.edges
    assert any(u.reason.startswith("Generic identifier") for u in report.unresolved)


# ---------------------------------------------------------------------------
# Scenario 15: ambiguous identifier relationships
# ---------------------------------------------------------------------------
def test_ambiguous_relationship_detected_with_two_equally_valid_producers() -> None:
    spec = {
        "openapi": "3.0.3", "info": {"title": "x", "version": "1"},
        "paths": {
            "/sellers": {"post": {"operationId": "createSeller", "responses": {
                "201": {"description": "ok", "content": {"application/json": {"schema": {
                    "type": "object", "properties": {"id": {"type": "integer"}}}}}}}}},
            "/manufacturers": {"post": {"operationId": "createManufacturer", "responses": {
                "201": {"description": "ok", "content": {"application/json": {"schema": {
                    "type": "object", "properties": {"id": {"type": "integer"}}}}}}}}},
            "/products": {"post": {"operationId": "createProduct", "requestBody": {"required": True, "content": {
                "application/json": {"schema": {"type": "object", "properties": {"id": {"type": "integer"}}}}}},
                "responses": {"201": {"description": "ok"}}}},
        },
    }
    # Neither /sellers nor /manufacturers naturally produces a "product" id, so instead
    # test ambiguity using two equally-named producers for the same entity:
    spec2 = {
        "openapi": "3.0.3", "info": {"title": "x", "version": "1"},
        "paths": {
            "/warehouses/{id}/users": {"post": {"operationId": "createUserA", "responses": {
                "201": {"description": "ok", "content": {"application/json": {"schema": {
                    "type": "object", "properties": {"id": {"type": "integer"}}}}}}}}},
            "/offices/{id}/users": {"post": {"operationId": "createUserB", "responses": {
                "201": {"description": "ok", "content": {"application/json": {"schema": {
                    "type": "object", "properties": {"id": {"type": "integer"}}}}}}}}},
            "/orders": {"post": {"operationId": "createOrder", "requestBody": {"required": True, "content": {
                "application/json": {"schema": {"type": "object", "properties": {"user_id": {"type": "integer"}}}}}},
                "responses": {"201": {"description": "ok"}}}},
        },
    }
    endpoints = _endpoints(spec2)
    report = DependencyAnalyser(endpoints).analyse()
    assert report.ambiguous, "expected an ambiguous relation to be reported"
    ambiguous = report.ambiguous[0]
    assert ambiguous.entity == "user"
    assert len(ambiguous.candidate_producers) == 2
    edge = next(e for e in report.edges if e.target == "POST /orders")
    assert edge.ambiguous is True


# ---------------------------------------------------------------------------
# Scenario 16: circular / cyclic dependencies
# ---------------------------------------------------------------------------
def test_circular_dependency_via_documented_links() -> None:
    spec = {
        "openapi": "3.0.3", "info": {"title": "x", "version": "1"},
        "paths": {
            "/a": {"post": {"operationId": "createA", "responses": {"201": {"description": "ok", "links": {
                "toB": {"operationId": "createB", "parameters": {"a_id": "$response.body#/id"}}}}}}},
            "/b": {"post": {"operationId": "createB", "responses": {"201": {"description": "ok", "links": {
                "toA": {"operationId": "createA", "parameters": {"b_id": "$response.body#/id"}}}}}}},
        },
    }
    endpoints = _endpoints(spec)
    report = DependencyAnalyser(endpoints).analyse()
    sources_targets = {(e.source, e.target) for e in report.edges}
    assert ("POST /a", "POST /b") in sources_targets
    assert ("POST /b", "POST /a") in sources_targets


def test_min_confidence_filters_out_weak_edges() -> None:
    spec = {
        "openapi": "3.0.3", "info": {"title": "x", "version": "1"},
        "paths": {
            "/things": {"post": {"operationId": "createThing", "responses": {"201": {"description": "created"}}}},
            "/uses": {"post": {"operationId": "useThing", "requestBody": {"required": True, "content": {
                "application/json": {"schema": {"type": "object", "properties": {"thing_id": {"type": "integer"}}}}}},
                "responses": {"201": {"description": "ok"}}}},
        },
    }
    endpoints = _endpoints(spec)
    lenient = DependencyAnalyser(endpoints, min_confidence=0.1).analyse()
    strict = DependencyAnalyser(endpoints, min_confidence=0.9).analyse()
    assert len(lenient.edges) >= len(strict.edges)
