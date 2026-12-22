"""The intermediate relational model Module 2 builds from Module 1's output.

This is the data structure ``entity_mapper``/``relationship_mapper`` produce
and ``synthetic_generator`` consumes. Keeping it as plain dataclasses (rather
than re-using Module 1's Pydantic models) makes clear that this *is* a new,
distinct model — a relational schema, not an API schema — even though every
field on it was derived from Module 1's output.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Literal


class FieldRole(str, Enum):
    PRIMARY_KEY = "primary_key"
    FOREIGN_KEY = "foreign_key"
    ATTRIBUTE = "attribute"


@dataclass
class FieldSpec:
    """One column of a relational entity, derived from a Module 1 FlatField."""

    name: str
    type: str | None  # integer | string | number | boolean | object | array | None
    format: str | None = None
    required: bool = False
    nullable: bool = False
    enum: list[Any] | None = None
    minimum: float | None = None
    maximum: float | None = None
    min_length: int | None = None
    max_length: int | None = None
    pattern: str | None = None
    role: FieldRole = FieldRole.ATTRIBUTE
    references_entity: str | None = None  # set when role == FOREIGN_KEY
    source_path: str = ""  # original dotted path in the Module 1 schema, for traceability


class EntityKind(str, Enum):
    ROOT = "root"  # a standalone resource with its own endpoints (User, Product, Order, ...)
    CHILD = "child"  # exists only nested inside a parent's array property (order_item)


@dataclass
class EntitySpec:
    name: str  # singular, lower_snake_case: "user", "order_item"
    kind: EntityKind
    source_schema: str  # Module 1 component schema name this entity was derived from
    fields: list[FieldSpec] = field(default_factory=list)
    primary_key: str | None = None
    primary_key_is_synthetic: bool = False  # True when no natural key was found in the schema
    parent_entity: str | None = None  # set when kind == CHILD: the entity whose array this lives in
    parent_array_field: str | None = None  # the property name on the parent (e.g. "items")
    value_objects: dict[str, list[FieldSpec]] = field(default_factory=dict)  # embedded objects, e.g. "shipping_address"
    source_endpoints: list[str] = field(default_factory=list)  # provenance: operation_keys this entity came from

    def field_names(self) -> list[str]:
        return [f.name for f in self.fields]


RelationshipKind = Literal["one_to_many", "many_to_many", "one_to_one"]


@dataclass
class EvidenceRef:
    """A Module 1 dependency edge that corroborates a schema-derived relationship."""

    operation_pair: tuple[str, str]
    evidence_kind: str  # "documented" | "inferred" (as reported by Module 1)
    confidence_score: float


@dataclass
class RelationshipSpec:
    kind: RelationshipKind
    from_entity: str  # the "many" side for one_to_many; either side for many_to_many
    to_entity: str
    fk_field: str  # the foreign-key column name on from_entity
    via_entity: str | None = None  # the junction/child entity, for many_to_many
    api_evidence: EvidenceRef | None = None
    basis: str = "schema_naming"  # "schema_naming" | "schema_naming+api_dependency"

    def is_corroborated(self) -> bool:
        """Whether a Module 1 dependency edge independently supports this relationship.

        False does NOT mean the relationship is wrong — only that it rests on
        schema field naming alone and was not additionally observed in
        Module 1's request/response dependency analysis. Never reported as a
        confirmed database constraint either way: OpenAPI schemas do not
        declare foreign keys, so every relationship here is an inference.
        """
        return self.api_evidence is not None


@dataclass
class AmbiguousRelationship:
    """A plausible relationship Module 2 deliberately did NOT create.

    Surfaced so a human can configure it explicitly rather than have Module 2
    guess silently.
    """

    entity: str
    note: str
    candidates: list[str] = field(default_factory=list)


@dataclass
class RelationalModel:
    """The complete, API-agnostic intermediate model for one specification."""

    source_api_title: str | None
    entities: dict[str, EntitySpec] = field(default_factory=dict)
    relationships: list[RelationshipSpec] = field(default_factory=list)
    ambiguous: list[AmbiguousRelationship] = field(default_factory=list)
    excluded_schemas: dict[str, str] = field(default_factory=dict)  # schema name -> reason excluded

    def generation_order(self) -> list[str]:
        """Topological order (parents/targets before dependants) via NetworkX."""
        import networkx as nx

        graph = nx.DiGraph()
        graph.add_nodes_from(self.entities)
        for entity in self.entities.values():
            if entity.parent_entity:
                graph.add_edge(entity.parent_entity, entity.name)
        for rel in self.relationships:
            if rel.to_entity in self.entities:
                graph.add_edge(rel.to_entity, rel.from_entity)
        if not nx.is_directed_acyclic_graph(graph):
            cycle = next(iter(nx.simple_cycles(graph)))
            raise ValueError(f"Entity relationships contain a cycle, which cannot be generated in order: {cycle}")
        return list(nx.topological_sort(graph))

    def relationships_for(self, entity_name: str) -> list[RelationshipSpec]:
        return [r for r in self.relationships if r.from_entity == entity_name]
