from __future__ import annotations

from app.module3_behaviour_engine.dependency_processor import build_dependency_graph


def test_every_endpoint_is_indexed(module1_result, dependency_graph):
    assert len(dependency_graph.endpoints_by_key) == len(module1_result.endpoints)
    for ep in module1_result.endpoints:
        assert dependency_graph.endpoint(ep.operation_key) is ep


def test_documented_order_link_is_found_and_marked_documented(dependency_graph):
    edges = dependency_graph.producers_for("GET /orders/{order_id}", entity="order")
    assert edges, "Expected a real edge from POST /orders to GET /orders/{order_id}"
    assert any(e.evidence_kind == "documented" and e.source == "POST /orders" for e in edges)


def test_best_producer_picks_highest_confidence(dependency_graph):
    best = dependency_graph.best_producer_for("GET /orders/{order_id}", "order")
    assert best is not None
    assert best.confidence_score == 1.0


def test_no_producer_returns_none_not_a_guess(dependency_graph):
    assert dependency_graph.best_producer_for("GET /health", "nonexistent_entity") is None


def test_execution_layers_respect_dependency_order(module1_result, dependency_graph):
    assert dependency_graph.execution_layers
    position = {key: i for i, layer in enumerate(dependency_graph.execution_layers) for key in layer}
    for edge in module1_result.dependencies:
        if edge.source in position and edge.target in position:
            assert position[edge.source] <= position[edge.target]


def test_ambiguous_relations_are_kept_not_dropped(module1_result, dependency_graph):
    assert len(dependency_graph.ambiguous) == len(module1_result.ambiguous_relations)


def test_operations_of_kind_filters_correctly(dependency_graph):
    creates = dependency_graph.operations_of_kind("create")
    assert all(ep.operation_kind == "create" for ep in creates)
    user_creates = dependency_graph.operations_of_kind("create", resource_entity="user")
    assert all(ep.resource_entity == "user" for ep in user_creates)


def test_graph_handles_a_result_with_no_graph_analysis(module1_result):
    stripped = module1_result.model_copy(update={"graph_analysis": None})
    graph = build_dependency_graph(stripped)
    assert graph.execution_layers  # falls back to a single layer, never crashes
    assert set(graph.execution_layers[0]) == set(graph.endpoints_by_key)
