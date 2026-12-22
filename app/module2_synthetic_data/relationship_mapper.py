"""Detect foreign keys, cardinality and many-to-many junctions.

Two independent sources of evidence are combined, and never conflated:

* **Schema naming** (`app.module1_spec_analyser.naming`, re-used as-is): a
  field named like ``<entity>_id`` is a foreign-key *candidate* pointing at
  that entity. This alone is enough to create the relationship — OpenAPI
  schemas simply do not declare foreign keys any more explicitly than this.
* **Module 1's dependency graph**: when an edge independently shows one
  operation's response producing the same entity's identifier and another
  operation (that creates/updates the entity owning the FK field) consuming
  it in its request body, the relationship is *additionally* corroborated.
  Its absence does not invalidate the relationship; it is simply reported
  honestly as schema-naming only (see ``RelationshipSpec.is_corroborated``).

A structural one-to-many (parent -> child entity, from the nested array) is
always added for every child entity. A many-to-many is derived whenever a
child entity has exactly one foreign key to a root entity other than its own
parent (the classic line-item/junction-table pattern).
"""
from __future__ import annotations

import logging

from app.models.api_models import AnalysisResult, DependencyEdge, EndpointInfo
from app.module1_spec_analyser.naming import parse_identifier_name
from app.module2_synthetic_data.models import (
    AmbiguousRelationship,
    EntityKind,
    EvidenceRef,
    FieldRole,
    RelationalModel,
    RelationshipSpec,
)

logger = logging.getLogger(__name__)


def map_relationships(model: RelationalModel, result: AnalysisResult) -> None:
    """Populate ``model.relationships`` and ``model.ambiguous`` in place."""
    endpoints_by_key = {ep.operation_key: ep for ep in result.endpoints}
    creating_op_by_entity = _creating_operations_by_entity(model, result.endpoints)

    for entity in list(model.entities.values()):
        if entity.kind == EntityKind.CHILD:
            parent_fk = next(f for f in entity.fields if f.role == FieldRole.FOREIGN_KEY and f.references_entity == entity.parent_entity)
            model.relationships.append(RelationshipSpec(
                kind="one_to_many", from_entity=entity.name, to_entity=entity.parent_entity,  # type: ignore[arg-type]
                fk_field=parent_fk.name, basis="schema_structure",
            ))

        for f in entity.fields:
            if f.role != FieldRole.ATTRIBUTE:
                continue
            ident = parse_identifier_name(f.name)
            if ident is None or ident.is_generic or ident.entity is None:
                continue
            target = ident.entity
            if target == entity.name:
                continue  # a field naming its own entity is not a cross-entity reference
            if target not in model.entities:
                model.ambiguous.append(AmbiguousRelationship(
                    entity=entity.name,
                    note=(f"Field '{f.name}' is shaped like a foreign key to an entity named '{target}', "
                          "but no such entity was derived from the specification; left as a plain attribute."),
                ))
                continue
            f.role = FieldRole.FOREIGN_KEY
            f.references_entity = target
            evidence = _find_api_evidence(result.dependencies, target, creating_op_by_entity.get(entity.name, []))
            model.relationships.append(RelationshipSpec(
                kind="one_to_many", from_entity=entity.name, to_entity=target, fk_field=f.name,
                api_evidence=evidence, basis="schema_naming+api_dependency" if evidence else "schema_naming",
            ))

    _derive_many_to_many(model)
    _flag_missing_owner_relationships(model, endpoints_by_key)


def _creating_operations_by_entity(model: RelationalModel, endpoints: list[EndpointInfo]) -> dict[str, list[str]]:
    """operation_keys that create (POST, operation_kind == 'create') each root entity."""
    out: dict[str, list[str]] = {}
    for entity in model.entities.values():
        if entity.kind != EntityKind.ROOT:
            continue
        keys = [
            ep.operation_key for ep in endpoints
            if ep.operation_key in entity.source_endpoints and ep.operation_kind == "create"
        ]
        if keys:
            out[entity.name] = keys
    return out


def _find_api_evidence(dependencies: list[DependencyEdge], target_entity: str, consumer_ops: list[str]) -> EvidenceRef | None:
    if not consumer_ops:
        return None
    candidates = [e for e in dependencies if e.target in consumer_ops and target_entity in e.identifiers]
    if not candidates:
        return None
    best = max(candidates, key=lambda e: e.confidence_score)
    return EvidenceRef(operation_pair=(best.source, best.target), evidence_kind=best.evidence_kind, confidence_score=best.confidence_score)


def _derive_many_to_many(model: RelationalModel) -> None:
    for entity in model.entities.values():
        if entity.kind != EntityKind.CHILD:
            continue
        other_fks = [
            f for f in entity.fields
            if f.role == FieldRole.FOREIGN_KEY and f.references_entity not in {entity.parent_entity, None}
        ]
        if len(other_fks) == 1:
            model.relationships.append(RelationshipSpec(
                kind="many_to_many", from_entity=entity.parent_entity, to_entity=other_fks[0].references_entity,  # type: ignore[arg-type]
                fk_field=other_fks[0].name, via_entity=entity.name, basis="schema_structure+schema_naming",
            ))
        elif len(other_fks) > 1:
            model.ambiguous.append(AmbiguousRelationship(
                entity=entity.name,
                note=(f"'{entity.name}' has {len(other_fks)} foreign keys besides its parent link "
                      f"({', '.join(f.name for f in other_fks)}); which pair forms a many-to-many "
                      "junction is ambiguous and was left unconfigured."),
                candidates=[f.references_entity for f in other_fks if f.references_entity],
            ))


def _flag_missing_owner_relationships(model: RelationalModel, endpoints_by_key: dict[str, EndpointInfo]) -> None:
    """Heuristic: an entity created only under authentication, but with no FK to any
    user-like entity, is plausibly owned by 'the current user' with no visible column
    for it. This is reported, never fabricated as an actual foreign key."""
    user_like = {name for name, e in model.entities.items() if name in {"user", "account", "customer", "member"}}
    if not user_like:
        return
    for entity in model.entities.values():
        if entity.kind != EntityKind.ROOT or entity.name in user_like:
            continue
        own_fk_targets = {f.references_entity for f in entity.fields if f.role == FieldRole.FOREIGN_KEY}
        if own_fk_targets & user_like:
            continue
        creating = [ep for key, ep in endpoints_by_key.items() if key in entity.source_endpoints and ep.operation_kind == "create"]
        if any(ep.security.auth_required for ep in creating):
            model.ambiguous.append(AmbiguousRelationship(
                entity=entity.name,
                note=(f"'{entity.name}' is created under required authentication but has no field "
                      f"referencing {' / '.join(sorted(user_like))}; it is likely implicitly owned by the "
                      "authenticated caller (via the bearer token/session), which the schema does not expose "
                      "as a column. Add an explicit owner foreign key manually if per-user isolation must be modelled."),
                candidates=sorted(user_like),
            ))
