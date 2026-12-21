"""NetworkX dependency graph: construction, statistics and cycle detection."""
from __future__ import annotations

import json
import logging
from itertools import islice
from typing import Any

import networkx as nx

from app.models.api_models import (
    DependencyEdge,
    EndpointInfo,
    GraphAnalysis,
    GraphEdge,
    GraphModel,
    GraphNode,
)

logger = logging.getLogger(__name__)


def build_graph(endpoints: list[EndpointInfo], edges: list[DependencyEdge]) -> nx.DiGraph:
    """Build a directed graph: nodes are operations, edges are producer -> consumer."""
    graph = nx.DiGraph()
    for index, ep in enumerate(endpoints):
        graph.add_node(
            ep.operation_key,
            order=index,
            operation_id=ep.operation_id,
            method=ep.method,
            path=ep.path,
            summary=ep.summary,
            tags=list(ep.tags),
            operation_kind=ep.operation_kind,
            resource_entity=ep.resource_entity,
            auth_required=ep.security.auth_required,
        )
    for edge in edges:
        if edge.source not in graph or edge.target not in graph:
            logger.warning("Edge %s -> %s refers to an unknown node; skipped.", edge.source, edge.target)
            continue
        if graph.has_edge(edge.source, edge.target):  # defensive: never create duplicate edges
            continue
        graph.add_edge(
            edge.source,
            edge.target,
            relationship_type=edge.relationship_type,
            evidence_kind=edge.evidence_kind,
            confidence_level=edge.confidence_level,
            confidence_score=edge.confidence_score,
            ambiguous=edge.ambiguous,
            identifiers=list(edge.identifiers),
            explanation=edge.explanation,
        )
    return graph


def _canonical_cycle(cycle: list[str]) -> list[str]:
    start = cycle.index(min(cycle))
    return cycle[start:] + cycle[:start]


def analyse_graph(graph: nx.DiGraph, edges: list[DependencyEdge], max_cycles: int = 50) -> GraphAnalysis:
    """Compute graph statistics required by the specification."""
    order = {n: d["order"] for n, d in graph.nodes(data=True)}

    def ordered(nodes) -> list[str]:  # type: ignore[no-untyped-def]
        return sorted(nodes, key=lambda n: order[n])

    independent = [n for n in graph if graph.in_degree(n) == 0 and graph.out_degree(n) == 0]
    no_incoming = [n for n in graph if graph.in_degree(n) == 0]
    no_outgoing = [n for n in graph if graph.out_degree(n) == 0]
    entry_points = [n for n in no_incoming if graph.out_degree(n) > 0]
    completion_points = [n for n in no_outgoing if graph.in_degree(n) > 0]

    is_dag = nx.is_directed_acyclic_graph(graph)
    raw_cycles = list(islice(nx.simple_cycles(graph), max_cycles + 1))
    truncated = len(raw_cycles) > max_cycles
    cycles = sorted((_canonical_cycle(c) for c in raw_cycles[:max_cycles]), key=lambda c: (len(c), [order[n] for n in c]))
    cyclic_groups = [ordered(c) for c in nx.strongly_connected_components(graph) if len(c) > 1]
    cyclic_groups.sort(key=lambda g: order[g[0]])

    condensed = nx.condensation(graph)
    layers: list[list[str]] = []
    for generation in nx.topological_generations(condensed):
        members: list[str] = []
        for comp in generation:
            members.extend(condensed.nodes[comp]["members"])
        layers.append(ordered(members))

    longest = ordered_path = None
    if is_dag and graph.number_of_nodes():
        longest = nx.dag_longest_path(graph)
        ordered_path = list(longest)

    distribution = {"high": 0, "medium": 0, "low": 0}
    for edge in edges:
        distribution[edge.confidence_level] += 1

    return GraphAnalysis(
        node_count=graph.number_of_nodes(),
        edge_count=graph.number_of_edges(),
        independent_operations=ordered(independent),
        operations_without_incoming=ordered(no_incoming),
        operations_without_outgoing=ordered(no_outgoing),
        workflow_entry_points=ordered(entry_points),
        workflow_completion_points=ordered(completion_points),
        weakly_connected_components=nx.number_weakly_connected_components(graph) if graph.number_of_nodes() else 0,
        is_dag=is_dag,
        cycles=cycles,
        cycle_count=len(cycles),
        cycles_truncated=truncated,
        cyclic_groups=cyclic_groups,
        documented_edge_count=sum(1 for e in edges if e.evidence_kind == "documented"),
        inferred_edge_count=sum(1 for e in edges if e.evidence_kind == "inferred"),
        ambiguous_edge_count=sum(1 for e in edges if e.ambiguous),
        confidence_distribution=distribution,
        execution_layers=layers,
        longest_path=ordered_path,
    )


def graph_to_model(graph: nx.DiGraph) -> GraphModel:
    """Convert the NetworkX graph into the serialisable :class:`GraphModel`."""
    nodes = [
        GraphNode(
            id=key,
            operation_id=data["operation_id"],
            method=data["method"],
            path=data["path"],
            summary=data.get("summary"),
            tags=data.get("tags", []),
            operation_kind=data["operation_kind"],
            resource_entity=data.get("resource_entity"),
            auth_required=data.get("auth_required", False),
        )
        for key, data in sorted(graph.nodes(data=True), key=lambda kv: kv[1]["order"])
    ]
    edges = [
        GraphEdge(
            source=u,
            target=v,
            relationship_type=d["relationship_type"],
            evidence_kind=d["evidence_kind"],
            confidence_level=d["confidence_level"],
            confidence_score=d["confidence_score"],
            ambiguous=d["ambiguous"],
            identifiers=d["identifiers"],
            explanation=d["explanation"],
        )
        for u, v, d in sorted(graph.edges(data=True), key=lambda e: (graph.nodes[e[0]]["order"], graph.nodes[e[1]]["order"]))
    ]
    return GraphModel(directed=True, nodes=nodes, edges=edges)


def graphml_safe_copy(graph: nx.DiGraph) -> nx.DiGraph:
    """GraphML only supports scalar attributes; encode lists as JSON strings and drop ``None``."""

    def clean(attrs: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key, value in attrs.items():
            if value is None:
                continue
            out[key] = json.dumps(value) if isinstance(value, (list, dict)) else value
        return out

    safe = nx.DiGraph()
    for node, attrs in graph.nodes(data=True):
        safe.add_node(node, **clean(attrs))
    for u, v, attrs in graph.edges(data=True):
        safe.add_edge(u, v, **clean(attrs))
    return safe


def graph_to_graphml(graph: nx.DiGraph) -> str:
    """Serialise the graph as a GraphML document."""
    return "\n".join(nx.generate_graphml(graphml_safe_copy(graph)))
