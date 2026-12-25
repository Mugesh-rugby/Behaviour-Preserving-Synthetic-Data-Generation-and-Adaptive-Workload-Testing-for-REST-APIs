"""Normalise one Module 1 component schema into a flat list of :class:`FieldSpec`.

Module 1 already flattens every schema catalogue entry into dotted
``FlatField`` paths (``app.models.api_models.SchemaCatalogueEntry.fields``).
This module's job is narrower: turn *top-level* fields of one component into
:class:`FieldSpec` objects (roles are assigned later, by ``entity_mapper``),
and separately capture nested embedded objects (value objects, e.g.
``shipping_address``) as their own field lists, since those are stored
differently (see ``models.EntitySpec.value_objects``).

Only top-level (depth-1) fields become entity columns; a nested object that
is NOT an array of another known entity is a value object, recursed into
once via :func:`value_object_fields`. Arrays of scalars are kept as an
``array`` typed field (generated as a small JSON-encodable list); arrays of
objects are handled by ``entity_mapper`` (they are either a child entity or,
if nothing else references that shape, ignored with a warning).
"""
from __future__ import annotations

from app.models.api_models import SchemaCatalogueEntry, SchemaNode
from app.module2_synthetic_data.models import FieldSpec


def top_level_fields(entry: SchemaCatalogueEntry) -> list[FieldSpec]:
    """Depth-1 scalar/array/enum fields of a component schema."""
    node = entry.schema_node
    fields: list[FieldSpec] = []
    for name, prop in node.properties.items():
        if prop.type == "object" and prop.properties and not prop.ref:
            continue  # anonymous nested object: handled by value_object_fields
        if prop.ref and prop.type == "object" and prop.properties:
            continue  # named nested object (e.g. Address): a value object, not a column
        fields.append(_to_field_spec(name, prop, name in node.required_fields, path=name))
    return fields


def value_object_fields(prop: SchemaNode, prefix: str) -> list[FieldSpec]:
    """Flatten one embedded object (anonymous or a $ref to a value-object schema)."""
    fields: list[FieldSpec] = []
    for name, child in prop.properties.items():
        if child.type == "object" and child.properties:
            fields.extend(value_object_fields(child, f"{prefix}.{name}"))
            continue
        fields.append(_to_field_spec(name, child, name in prop.required_fields, path=f"{prefix}.{name}"))
    return fields


def embedded_object_properties(entry: SchemaCatalogueEntry) -> dict[str, SchemaNode]:
    """Top-level properties of a component that are themselves non-array objects."""
    node = entry.schema_node
    return {
        name: prop
        for name, prop in node.properties.items()
        if prop.type == "object" and prop.properties
    }


def array_item_ref_names(entry: SchemaCatalogueEntry) -> dict[str, str]:
    """Top-level array properties that hold objects referencing a component, e.g. ``items`` -> ``OrderItemInput``."""
    node = entry.schema_node
    out: dict[str, str] = {}
    for name, prop in node.properties.items():
        if prop.type == "array" and prop.items is not None and prop.items.ref_name:
            out[name] = prop.items.ref_name
    return out


def schema_node_to_field_spec(name: str, prop: SchemaNode, required: bool, path: str) -> FieldSpec:
    """Public entry point for ``_to_field_spec``, for other modules (e.g. Module 3's
    ``request_builder``) that need the same SchemaNode -> FieldSpec conversion for a
    node that isn't reached through a :class:`SchemaCatalogueEntry` (an endpoint's
    inline request-body schema, say). Kept as a thin public alias rather than
    duplicating the conversion logic a second time."""
    return _to_field_spec(name, prop, required, path)


def _to_field_spec(name: str, prop: SchemaNode, required: bool, path: str) -> FieldSpec:
    return FieldSpec(
        name=name,
        type=prop.type,
        format=prop.format,
        required=required,
        nullable=prop.nullable,
        enum=prop.enum,
        minimum=prop.minimum,
        maximum=prop.maximum,
        min_length=prop.min_length,
        max_length=prop.max_length,
        pattern=prop.pattern,
        source_path=path,
    )
