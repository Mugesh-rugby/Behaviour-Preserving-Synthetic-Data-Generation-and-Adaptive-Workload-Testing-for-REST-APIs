"""Index Module 1's endpoints and dependency graph for workflow construction (Feature 2).

This module only *reads* what Module 1 already computed. It never invents a
dependency edge, never upgrades an "inferred" edge to "documented", and keeps
every ambiguous/unresolved relation Module 1 reported instead of dropping it.
"""
from __future__ import annotations

from dataclasses import dataclass

from app.models.api_models import AmbiguousRelation, AnalysisResult, DependencyEdge, EndpointInfo


@dataclass
class DependencyGraph:
    """A lookup-friendly view over one Module 1 ``AnalysisResult``."""

    endpoints_by_key: dict[str, EndpointInfo]
    edges_by_target: dict[str, list[DependencyEdge]]  # consumer operation_key -> edges that feed it
    edges_by_source: dict[str, list[DependencyEdge]]  # producer operation_key -> edges it feeds
    ambiguous: list[AmbiguousRelation]
    entry_points: list[str]
    completion_points: list[str]
    execution_layers: list[list[str]]

    def endpoint(self, operation_key: str) -> EndpointInfo | None:
        return self.endpoints_by_key.get(operation_key)

    def producers_for(self, operation_key: str, entity: str | None = None) -> list[DependencyEdge]:
        """Edges that supply an identifier consumed by ``operation_key``, optionally
        filtered to one entity (e.g. only the edge that supplies ``order``)."""
        edges = self.edges_by_target.get(operation_key, [])
        if entity is None:
            return edges
        return [e for e in edges if entity in e.identifiers]

    def best_producer_for(self, operation_key: str, entity: str) -> DependencyEdge | None:
        """The highest-confidence edge supplying ``entity`` to ``operation_key``, if any.
        Never guesses when there is no edge at all - returns ``None``, which callers
        must handle explicitly rather than fabricating a value."""
        candidates = self.producers_for(operation_key, entity)
        if not candidates:
            return None
        return max(candidates, key=lambda e: e.confidence_score)

    def operations_of_kind(self, kind: str, resource_entity: str | None = None) -> list[EndpointInfo]:
        return [
            ep for ep in self.endpoints_by_key.values()
            if ep.operation_kind == kind and (resource_entity is None or ep.resource_entity == resource_entity)
        ]


def build_dependency_graph(result: AnalysisResult) -> DependencyGraph:
    endpoints_by_key = {ep.operation_key: ep for ep in result.endpoints}

    edges_by_target: dict[str, list[DependencyEdge]] = {}
    edges_by_source: dict[str, list[DependencyEdge]] = {}
    for edge in result.dependencies:
        edges_by_target.setdefault(edge.target, []).append(edge)
        edges_by_source.setdefault(edge.source, []).append(edge)

    if result.graph_analysis is not None:
        entry_points = list(result.graph_analysis.workflow_entry_points)
        completion_points = list(result.graph_analysis.workflow_completion_points)
        execution_layers = [list(layer) for layer in result.graph_analysis.execution_layers]
    else:
        # No graph analysis available (e.g. a single-endpoint spec): every
        # endpoint with no incoming edge is a reasonable entry point, and
        # there is exactly one "layer" since nothing depends on anything else.
        has_incoming = {edge.target for edge in result.dependencies}
        entry_points = [key for key in endpoints_by_key if key not in has_incoming]
        has_outgoing = {edge.source for edge in result.dependencies}
        completion_points = [key for key in endpoints_by_key if key not in has_outgoing]
        execution_layers = [list(endpoints_by_key)]

    return DependencyGraph(
        endpoints_by_key=endpoints_by_key,
        edges_by_target=edges_by_target,
        edges_by_source=edges_by_source,
        ambiguous=list(result.ambiguous_relations),
        entry_points=entry_points,
        completion_points=completion_points,
        execution_layers=execution_layers,
    )
