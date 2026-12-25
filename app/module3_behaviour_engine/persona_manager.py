"""Resolve a persona's abstract *role sequence* to concrete Module 1 operations.

A persona (``config.PersonaConfig``) names roles such as ``"login"`` or
``"add_to_cart"``, never a literal path - the brief is explicit that the
engine must not hardcode sample-specific endpoints. This module is the only
place that turns a role into an actual ``operation_key``, using only
information Module 1 already computed (``operation_kind``, ``resource_entity``,
and the real dependency edges between operations) plus one piece of
configuration (``registration_entity``).

The heuristics below are necessarily heuristics - OpenAPI does not declare
"this is the shopping-cart endpoint" - so every resolver is documented with
exactly what it looks for, and returns ``None`` (never a wrong guess) when
nothing in the spec matches. A role that cannot be resolved is dropped from
the built workflow with a recorded reason (see ``workflow_builder.py``),
mirroring Modules 1-2's "flag, don't fabricate" rule.
"""
from __future__ import annotations

from dataclasses import dataclass

from app.models.api_models import EndpointInfo
from app.module3_behaviour_engine.config import SimulationConfig
from app.module3_behaviour_engine.dependency_processor import DependencyGraph


@dataclass
class RoleResolution:
    endpoint: EndpointInfo | None
    reason: str  # why this endpoint was chosen, or why none could be


def _resolve_register(graph: DependencyGraph, config: SimulationConfig) -> RoleResolution:
    candidates = [
        ep for ep in graph.operations_of_kind("create", config.registration_entity)
        if ep.operation_key in graph.entry_points or not ep.parameters
    ]
    if not candidates:
        return RoleResolution(None, f"No 'create' operation found for registration entity '{config.registration_entity}'.")
    chosen = sorted(candidates, key=lambda ep: ep.operation_key)[0]
    return RoleResolution(chosen, f"Create operation for entity '{config.registration_entity}'.")


def _resolve_login(graph: DependencyGraph) -> RoleResolution:
    candidates = [ep for ep in graph.endpoints_by_key.values() if ep.operation_kind == "authentication"]
    if not candidates:
        return RoleResolution(None, "No 'authentication' operation found in the specification.")
    chosen = sorted(candidates, key=lambda ep: ep.operation_key)[0]
    return RoleResolution(chosen, "Authentication operation.")


def _resolve_list_catalog(graph: DependencyGraph, config: SimulationConfig) -> RoleResolution:
    """The main "browsable" resource: the 'list' operation with the most
    downstream dependants (i.e. the most other operations consume an id it
    produces) - a generic proxy for "this is the catalog people act on next",
    without naming "product" anywhere."""
    candidates = [
        ep for ep in graph.operations_of_kind("list")
        if ep.resource_entity and ep.resource_entity != config.registration_entity
    ]
    if not candidates:
        return RoleResolution(None, "No 'list' operation (other than the registration entity) found.")
    scored = sorted(
        candidates,
        key=lambda ep: (-len(graph.edges_by_source.get(ep.operation_key, [])), ep.operation_key),
    )
    chosen = scored[0]
    return RoleResolution(chosen, "The 'list' operation with the most downstream dependants.")

def _resolve_read_catalog_item(graph: DependencyGraph, list_op: EndpointInfo | None) -> RoleResolution:
    if list_op is None:
        return RoleResolution(None, "No catalog 'list' operation was resolved, so there is nothing to read one item of.")
    fed_edges = graph.edges_by_source.get(list_op.operation_key, [])
    read_candidates = [
        (e, graph.endpoint(e.target)) for e in fed_edges
        if (ep := graph.endpoint(e.target)) is not None and ep.operation_kind == "read"
    ]
    if not read_candidates:
        return RoleResolution(None, f"No 'read' operation consumes an id produced by '{list_op.operation_key}'.")
    edge, chosen = max(read_candidates, key=lambda pair: pair[0].confidence_score)
    assert chosen is not None
    return RoleResolution(chosen, f"'read' operation fed by '{list_op.operation_key}' (confidence={edge.confidence_score}).")


def _resolve_add_to_cart_and_create_order(
    graph: DependencyGraph, list_op: EndpointInfo | None
) -> tuple[RoleResolution, RoleResolution]:
    """Disambiguate the two shapes of 'create' operation a catalog listing commonly
    feeds: a simple "add one item" call (consumes exactly one producer entity -
    the catalog item) versus a composite "place an order" call (consumes more
    than one distinct producer entity, e.g. both the catalog item and the
    logged-in user). This distinction - not the words "cart" or "order" - is
    what the resolver actually keys on, so it generalises to any spec with the
    same "simple create" vs "composite create" shape."""
    if list_op is None:
        empty = RoleResolution(None, "No catalog 'list' operation was resolved.")
        return empty, empty
    fed_edges = graph.edges_by_source.get(list_op.operation_key, [])
    create_targets: dict[str, EndpointInfo] = {}
    for e in fed_edges:
        ep = graph.endpoint(e.target)
        if ep is not None and ep.operation_kind == "create":
            create_targets[ep.operation_key] = ep

    def producer_entity_count(op: EndpointInfo) -> int:
        incoming = graph.edges_by_target.get(op.operation_key, [])
        entities: set[str] = set()
        for e in incoming:
            entities.update(e.identifiers)
        return len(entities)

    simple = [ep for ep in create_targets.values() if producer_entity_count(ep) <= 1]
    composite = [ep for ep in create_targets.values() if producer_entity_count(ep) > 1]

    add_to_cart = RoleResolution(None, "No simple (single-producer) 'create' operation fed by the catalog listing.")
    if simple:
        chosen = sorted(simple, key=lambda ep: ep.operation_key)[0]
        add_to_cart = RoleResolution(chosen, "Simple 'create' operation (consumes exactly one producer entity).")

    create_order = RoleResolution(None, "No composite (multi-producer) 'create' operation fed by the catalog listing.")
    if composite:
        chosen = sorted(composite, key=lambda ep: ep.operation_key)[0]
        create_order = RoleResolution(chosen, "Composite 'create' operation (consumes more than one producer entity).")
    return add_to_cart, create_order


def _resolve_read_order(graph: DependencyGraph, create_order_op: EndpointInfo | None) -> RoleResolution:
    if create_order_op is None:
        return RoleResolution(None, "No composite 'create' operation was resolved, so there is nothing to read back.")
    fed_edges = graph.edges_by_source.get(create_order_op.operation_key, [])
    read_candidates = [
        (e, graph.endpoint(e.target)) for e in fed_edges
        if (ep := graph.endpoint(e.target)) is not None and ep.operation_kind == "read"
    ]
    if not read_candidates:
        return RoleResolution(None, f"No 'read' operation consumes an id produced by '{create_order_op.operation_key}'.")
    # Prefer a *documented* edge (an OpenAPI Link) over an inferred one when both exist.
    edge, chosen = max(read_candidates, key=lambda pair: (pair[0].evidence_kind == "documented", pair[0].confidence_score))
    assert chosen is not None
    return RoleResolution(chosen, f"'read' operation fed by '{create_order_op.operation_key}' ({edge.evidence_kind}, confidence={edge.confidence_score}).")


class PersonaRoleResolver:
    """Resolves every role used by the configured personas once per simulation run,
    so the (deterministic, spec-wide) resolution is computed a single time and
    every persona/iteration reuses the same answers."""

    def __init__(self, graph: DependencyGraph, config: SimulationConfig) -> None:
        self.graph = graph
        self.config = config
        self._resolutions: dict[str, RoleResolution] = {}
        self._resolve_all()

    def _resolve_all(self) -> None:
        register = _resolve_register(self.graph, self.config)
        login = _resolve_login(self.graph)
        list_catalog = _resolve_list_catalog(self.graph, self.config)
        read_catalog_item = _resolve_read_catalog_item(self.graph, list_catalog.endpoint)
        add_to_cart, create_order = _resolve_add_to_cart_and_create_order(self.graph, list_catalog.endpoint)
        read_order = _resolve_read_order(self.graph, create_order.endpoint)
        self._resolutions = {
            "register": register,
            "login": login,
            "list_products": list_catalog,
            "read_product": read_catalog_item,
            "add_to_cart": add_to_cart,
            "create_order": create_order,
            "read_order": read_order,
        }

    def resolve(self, role: str) -> RoleResolution:
        if role not in self._resolutions:
            return RoleResolution(None, f"Unknown role '{role}'.")
        return self._resolutions[role]

    def known_roles(self) -> list[str]:
        return list(self._resolutions)
