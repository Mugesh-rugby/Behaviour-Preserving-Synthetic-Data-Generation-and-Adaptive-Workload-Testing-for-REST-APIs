"""Decide which Module 1 component schemas are relational *entities*.

Algorithm
---------
OpenAPI component schemas play several different roles that only become
visible by looking at how they are *used* across the endpoint catalogue, not
from the schema alone:

1. **Root entity.** A component that is returned as a 2xx response of at
   least one operation, is an object type, and is not a thin "list envelope"
   (an object whose only substantial property is an array — e.g.
   ``ProductList``, which wraps ``Product``: the envelope itself is skipped
   and its item type is used instead).
2. **Child entity.** A component that never appears as its own top-level 2xx
   response, but *is* referenced as the item type of an array property
   nested inside a root entity (e.g. ``OrderItemInput`` inside
   ``Order.items``). Promoted to its own entity+table because it is a
   one-to-many child collection (an "order has many order items"), and
   because — per the project brief — it is exactly where a many-to-many
   relationship (Order↔Product) actually lives (see ``relationship_mapper``).
3. **Value object.** A nested object with no identifier-shaped field of its
   own and never referenced as the item of an array anywhere (e.g.
   ``Address``): stored as an embedded/JSON column on its owning entity, not
   a separate table.
4. **Request-only DTO.** A component only ever used as a request body
   (``UserRegistration``, ``LoginRequest``, ``CreateOrderRequest``, ...): not
   an entity in its own right. Its required/optional fields are not re-used
   here (the *response* shape is the source of truth for the stored record);
   this is a deliberate, documented scoping decision, not an oversight.
5. **Excluded.** Enum-only schemas (``OrderStatus``) become a column
   constraint wherever referenced, not an entity; error schemas
   (conventionally named ``Error`` or used only in non-2xx responses) are
   excluded outright.

Primary keys are detected as a property literally named ``id``, or named
``<entity>_id``, preferring one that is ``readOnly`` and of type integer or
string. If none is found, a surrogate ``<entity>_id`` integer key is
synthesised and the entity is flagged ``primary_key_is_synthetic``.
"""
from __future__ import annotations

import logging

from app.models.api_models import AnalysisResult, EndpointInfo, SchemaCatalogueEntry
from app.module1_spec_analyser.naming import singularize
from app.module2_synthetic_data.models import EntityKind, EntitySpec, FieldRole, FieldSpec, RelationalModel
from app.module2_synthetic_data.schema_analyser import (
    array_item_ref_names,
    embedded_object_properties,
    top_level_fields,
    value_object_fields,
)

logger = logging.getLogger(__name__)

ERROR_SCHEMA_NAMES = {"error", "problem", "problemdetails", "apierror"}
# Suffixes that mark a schema as a particular *representation* (an input/request shape)
# rather than part of the entity's name itself, e.g. "OrderItemInput" -> "OrderItem".
_NAME_NOISE_SUFFIXES = ("input", "request", "dto", "payload", "body")


def _entity_name(schema_name: str) -> str:
    """Component name -> lower_snake_case singular entity name (``CartItem`` -> ``cart_item``)."""
    import re

    words = re.findall(r"[A-Z]+(?=[A-Z][a-z]|\b)|[A-Z]?[a-z]+|\d+", schema_name)
    tokens = [w.lower() for w in words] or [schema_name.lower()]
    if len(tokens) > 1 and tokens[-1] in _NAME_NOISE_SUFFIXES:
        tokens = tokens[:-1]
    return "_".join(tokens[:-1] + [singularize(tokens[-1])])


def _is_list_envelope(entry: SchemaCatalogueEntry) -> str | None:
    """Return the referenced item schema name if ``entry`` is a thin list envelope."""
    node = entry.schema_node
    array_props = [p for p in node.properties.values() if p.type == "array"]
    non_array_props = [n for n, p in node.properties.items() if p.type != "array"]
    if len(array_props) == 1 and array_props[0].items is not None and array_props[0].items.ref_name:
        # allow a couple of scalar "envelope" fields (total, page, count, ...) alongside the array
        if all(n in {"total", "count", "page", "page_size", "has_more", "next", "next_page_token"} for n in non_array_props):
            return array_props[0].items.ref_name
    return None


def _response_schema_names(endpoints: list[EndpointInfo]) -> dict[str, list[str]]:
    """component name -> operation_keys that return it in a 2xx response."""
    usage: dict[str, list[str]] = {}
    for ep in endpoints:
        for response in ep.responses:
            if not response.status_code.startswith("2"):
                continue
            for node in response.content.values():
                if node is not None and node.ref_name and node.type == "object":
                    usage.setdefault(node.ref_name, []).append(ep.operation_key)
    return usage


def _only_authentication_responses(schema_name: str, response_usage: dict[str, list[str]], endpoints: list[EndpointInfo]) -> bool:
    """True if a schema is returned exclusively by login/token-style operations (not a stored resource)."""
    ops = {ep.operation_key: ep for ep in endpoints}
    keys = response_usage.get(schema_name, [])
    return bool(keys) and all(ops[k].operation_kind == "authentication" for k in keys if k in ops)


def build_entity_candidates(result: AnalysisResult) -> RelationalModel:
    """Classify every component schema and build root/child entities."""
    model = RelationalModel(source_api_title=result.summary.api_title)
    components: dict[str, SchemaCatalogueEntry] = {
        s.name: s for s in result.schemas if s.kind == "component" and s.name
    }
    response_usage = _response_schema_names(result.endpoints)

    envelopes: dict[str, str] = {}  # envelope name -> item entity schema name
    for name, entry in components.items():
        item = _is_list_envelope(entry)
        if item:
            envelopes[name] = item

    # Pass 1: root entities (object schemas returned directly in a 2xx response).
    root_schema_names: set[str] = set()
    for name, entry in components.items():
        if name in envelopes:
            model.excluded_schemas[name] = f"list envelope wrapping '{envelopes[name]}'; not an entity itself"
            continue
        if entry.schema_node.type != "object" or not entry.schema_node.properties:
            model.excluded_schemas[name] = "not an object schema with properties (likely an enum or scalar type)"
            continue
        if name.lower().replace("_", "") in ERROR_SCHEMA_NAMES:
            model.excluded_schemas[name] = "looks like an error/problem-detail schema"
            continue
        if name not in response_usage:
            model.excluded_schemas[name] = "never returned in a 2xx response; treated as a request-only input, not a stored entity"
            continue
        if _only_authentication_responses(name, response_usage, result.endpoints):
            model.excluded_schemas[name] = (
                "only ever returned by an authentication/login operation; a transient credential response, "
                "not a persisted resource"
            )
            continue
        root_schema_names.add(name)
        model.entities[_entity_name(name)] = _build_entity(name, entry, EntityKind.ROOT, source_endpoints=response_usage[name])

    # Pass 2: child entities — array items referenced from a root entity that are not themselves roots.
    for root_name in list(root_schema_names):
        entry = components[root_name]
        for array_field, item_ref in array_item_ref_names(entry).items():
            if item_ref in root_schema_names or item_ref not in components:
                continue
            child_entry = components[item_ref]
            if child_entry.schema_node.type != "object" or not child_entry.schema_node.properties:
                continue
            child_name = _entity_name(item_ref)
            if child_name in model.entities:
                continue  # already promoted via another parent array
            spec = _build_entity(item_ref, child_entry, EntityKind.CHILD, source_endpoints=[])
            spec.parent_entity = _entity_name(root_name)
            spec.parent_array_field = array_field
            _add_structural_parent_fk(spec)
            model.entities[child_name] = spec
            model.excluded_schemas.pop(item_ref, None)
            root_entity = model.entities[_entity_name(root_name)]
            root_entity.fields = [f for f in root_entity.fields if f.name != array_field]
            logger.info("Promoted '%s' to child entity '%s' of '%s' (nested under '%s.%s')",
                        item_ref, child_name, spec.parent_entity, root_name, array_field)

    # Anything left over that was never classified at all (not an object, or object with no properties
    # and not already excluded above) gets a generic exclusion reason for a complete audit trail.
    for name in components:
        if name not in model.excluded_schemas and _entity_name(name) not in model.entities:
            model.excluded_schemas[name] = "used only as a request body or nested value object, not a stored entity"

    return model


def _build_entity(schema_name: str, entry: SchemaCatalogueEntry, kind: EntityKind, source_endpoints: list[str]) -> EntitySpec:
    entity_name = _entity_name(schema_name)
    fields = top_level_fields(entry)
    spec = EntitySpec(name=entity_name, kind=kind, source_schema=schema_name, fields=fields, source_endpoints=source_endpoints)

    for prop_name, prop in embedded_object_properties(entry).items():
        spec.value_objects[prop_name] = value_object_fields(prop, prop_name)

    _assign_primary_key(spec, entity_name)
    return spec


def _add_structural_parent_fk(spec: EntitySpec) -> None:
    """A child entity is stored relationally with an explicit FK to its parent.

    The original (embedded) schema has no such field — it does not need one,
    since nesting *is* the relationship in the API representation — so this
    column is synthesised and clearly marked as structural, not schema-named.
    """
    assert spec.parent_entity is not None
    fk_name = f"{spec.parent_entity}_id"
    if fk_name in spec.field_names():
        fk_name = f"{spec.parent_entity}_ref_id"  # avoid colliding with a same-named existing field
    spec.fields.append(FieldSpec(
        name=fk_name, type="integer", required=True, nullable=False,
        role=FieldRole.FOREIGN_KEY, references_entity=spec.parent_entity,
        source_path=f"(synthesised: structural foreign key for nesting under '{spec.parent_array_field}')",
    ))


def _assign_primary_key(spec: EntitySpec, entity_name: str) -> None:
    candidates = [f for f in spec.fields if f.name == "id"] or [
        f for f in spec.fields if f.name == f"{entity_name}_id"
    ]
    # Prefer a read-only (server-assigned) integer/string identifier.
    candidates.sort(key=lambda f: (f.type not in {"integer", "string"},))
    if candidates:
        pk = candidates[0]
        pk.role = FieldRole.PRIMARY_KEY
        spec.primary_key = pk.name
        return

    logger.warning("Entity '%s' (schema '%s') has no natural identifier field; synthesising one.", entity_name, spec.source_schema)
    synthetic_name = f"{entity_name}_id"
    spec.fields.insert(0, FieldSpec(
        name=synthetic_name, type="integer", required=True, nullable=False,
        role=FieldRole.PRIMARY_KEY, source_path="(synthesised: no natural key found in the schema)",
    ))
    spec.primary_key = synthetic_name
    spec.primary_key_is_synthetic = True
