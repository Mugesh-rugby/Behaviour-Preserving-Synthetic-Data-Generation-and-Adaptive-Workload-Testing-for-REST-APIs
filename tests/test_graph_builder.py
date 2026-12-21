"""Tests for app.module1_spec_analyser.graph_builder."""
from __future__ import annotations

import networkx as nx

from app.module1_spec_analyser.dependency_analyser import DependencyAnalyser
from app.module1_spec_analyser.endpoint_extractor import EndpointExtractor
from app.module1_spec_analyser.graph_builder import analyse_graph, build_graph, graph_to_graphml, graph_to_model
from app.module1_spec_analyser.ref_resolver import RefResolver
from app.module1_spec_analyser.schema_analyser import SchemaAnalyser
from app.module1_spec_analyser.security_analyser import SecurityAnalyser


def _build(spec: dict):  # type: ignore[no-untyped-def]
    resolver = RefResolver(spec)
    endpoints = EndpointExtractor(spec, resolver, SchemaAnalyser(resolver), SecurityAnalyser(spec, resolver)).extract().endpoints
    report = DependencyAnalyser(endpoints).analyse()
    graph = build_graph(endpoints, report.edges)
    return endpoints, report, graph


def test_graph_node_and_edge_counts(ecommerce_spec: dict) -> None:
    endpoints, report, graph = _build(ecommerce_spec)
    assert graph.number_of_nodes() == len(endpoints)
    assert graph.number_of_edges() == len(report.edges)


def test_graph_is_dag_for_ecommerce_sample(ecommerce_spec: dict) -> None:
    _, report, graph = _build(ecommerce_spec)
    stats = analyse_graph(graph, report.edges)
    assert stats.is_dag is True
    assert stats.cycle_count == 0


def test_entry_and_completion_points(ecommerce_spec: dict) -> None:
    _, report, graph = _build(ecommerce_spec)
    stats = analyse_graph(graph, report.edges)
    assert "POST /users" in stats.workflow_entry_points
    assert "GET /orders/{order_id}" in stats.workflow_completion_points
    assert all(graph.in_degree(n) == 0 for n in stats.workflow_entry_points)
    assert all(graph.out_degree(n) == 0 for n in stats.workflow_completion_points)


def test_independent_operations_have_no_edges_at_all(ecommerce_spec: dict) -> None:
    _, report, graph = _build(ecommerce_spec)
    stats = analyse_graph(graph, report.edges)
    for node in stats.independent_operations:
        assert graph.in_degree(node) == 0
        assert graph.out_degree(node) == 0


def test_cycle_detection() -> None:
    spec = {
        "openapi": "3.0.3", "info": {"title": "x", "version": "1"},
        "paths": {
            "/a": {"post": {"operationId": "createA", "responses": {"201": {"description": "ok", "links": {
                "toB": {"operationId": "createB", "parameters": {"a_id": "$response.body#/id"}}}}}}},
            "/b": {"post": {"operationId": "createB", "responses": {"201": {"description": "ok", "links": {
                "toA": {"operationId": "createA", "parameters": {"b_id": "$response.body#/id"}}}}}}},
        },
    }
    _, report, graph = _build(spec)
    stats = analyse_graph(graph, report.edges)
    assert stats.is_dag is False
    assert stats.cycle_count >= 1
    assert len(stats.cyclic_groups) == 1
    assert set(stats.cyclic_groups[0]) == {"POST /a", "POST /b"}


def test_execution_layers_respect_edge_order(ecommerce_spec: dict) -> None:
    _, report, graph = _build(ecommerce_spec)
    stats = analyse_graph(graph, report.edges)
    position = {op: layer for layer, ops in enumerate(stats.execution_layers) for op in ops}
    for edge in report.edges:
        assert position[edge.source] < position[edge.target]


def test_no_duplicate_edges_in_networkx_graph(ecommerce_spec: dict) -> None:
    _, _, graph = _build(ecommerce_spec)
    assert not isinstance(graph, nx.MultiDiGraph)
    edge_list = list(graph.edges())
    assert len(edge_list) == len(set(edge_list))


def test_graph_json_export_roundtrip(ecommerce_spec: dict) -> None:
    endpoints, report, graph = _build(ecommerce_spec)
    model = graph_to_model(graph)
    assert len(model.nodes) == len(endpoints)
    assert len(model.edges) == len(report.edges)
    dumped = model.model_dump(mode="json")
    assert dumped["nodes"][0]["id"] == model.nodes[0].id


def test_graphml_export_is_well_formed_xml(ecommerce_spec: dict) -> None:
    import xml.etree.ElementTree as ET

    _, _, graph = _build(ecommerce_spec)
    xml_text = graph_to_graphml(graph)
    root = ET.fromstring(xml_text)  # raises if malformed
    assert root.tag.endswith("graphml")


def test_confidence_distribution_sums_to_edge_count(ecommerce_spec: dict) -> None:
    _, report, graph = _build(ecommerce_spec)
    stats = analyse_graph(graph, report.edges)
    assert sum(stats.confidence_distribution.values()) == len(report.edges)
