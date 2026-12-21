"""Schema analysis: resolve ``$ref`` and turn Schema Objects into :class:`SchemaNode` trees.

Algorithm
---------
``SchemaAnalyser.analyse`` walks a Schema Object recursively.

* ``$ref`` is resolved against the document. The path of references currently
  being expanded is tracked; meeting a reference again marks the node
  ``circular`` instead of recursing forever. Expansions that did not hit a
  cycle are cached per reference.
* ``allOf`` members are analysed and their properties/required lists are merged
  into the parent node (the individual members are kept in ``all_of``).
  ``oneOf``/``anyOf`` are kept as variants and *not* merged.
* ``nullable: true`` (3.0) and ``type: [x, "null"]`` (3.1) both set ``nullable``.
* A depth limit (``schema_max_depth``) marks deeper nodes ``truncated``.

``flatten_fields`` turns a node into dotted field paths for the dependency
analyser and for Module 2 (``items[].product_id``).
"""
from __future__ import annotations

import logging
from typing import Any

from app.models.api_models import (
    EndpointInfo,
    FlatField,
    SchemaCatalogueEntry,
    SchemaNode,
)

from .constants import make_local_ref
from .naming import parse_identifier_name
from .ref_resolver import RefError, RefResolver, ref_name

logger = logging.getLogger(__name__)


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _integer(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


class SchemaAnalyser:
    """Convert OpenAPI Schema Objects into resolved :class:`SchemaNode` trees."""

    def __init__(self, resolver: RefResolver, max_depth: int = 12) -> None:
        self.resolver = resolver
        self.max_depth = max_depth
        self._cache: dict[str, SchemaNode] = {}
        self._circular_hits = 0

    # -- public -----------------------------------------------------------
    def analyse(self, schema: Any, depth: int = 0, stack: tuple[str, ...] = ()) -> SchemaNode:
        if not isinstance(schema, dict):
            return SchemaNode()  # `true`/`false`/missing schema: nothing to say
        if isinstance(schema.get("$ref"), str):
            return self._analyse_ref(schema, depth, stack)
        if depth > self.max_depth:
            declared = schema.get("type")
            return SchemaNode(type=declared if isinstance(declared, str) else None, truncated=True)
        return self._analyse_inline(schema, depth, stack)

    def analyse_component(self, name: str) -> SchemaNode:
        """Analyse ``components.schemas[name]``."""
        return self.analyse({"$ref": make_local_ref("schemas", name)})

    # -- references -------------------------------------------------------
    def _analyse_ref(self, schema: dict, depth: int, stack: tuple[str, ...]) -> SchemaNode:
        ref: str = schema["$ref"]
        name = ref_name(ref)
        if ref in stack:
            self._circular_hits += 1
            return SchemaNode(ref=ref, ref_name=name, circular=True)
        if ref in self._cache:
            return self._cache[ref]
        try:
            target, _ = self.resolver.deref(schema)
        except RefError as exc:
            logger.debug("Unresolved schema reference %s (%s)", ref, exc.reason)
            return SchemaNode(ref=ref, ref_name=name, unresolved=True)

        hits_before = self._circular_hits
        if not isinstance(target, dict):
            node = SchemaNode()
        elif depth > self.max_depth:
            node = SchemaNode(truncated=True)
        else:
            node = self._analyse_inline(target, depth, stack + (ref,))
        update: dict[str, Any] = {"ref": ref, "ref_name": name}
        if isinstance(schema.get("description"), str):  # OpenAPI 3.1 allows sibling keywords
            update["description"] = schema["description"]
        node = node.model_copy(update=update)
        if self._circular_hits == hits_before and not node.truncated:
            self._cache[ref] = node
        return node

    # -- inline schema ----------------------------------------------------
    def _analyse_inline(self, schema: dict, depth: int, stack: tuple[str, ...]) -> SchemaNode:
        nullable = schema.get("nullable") is True
        declared = schema.get("type")
        type_name: str | None = None
        types: list[str] | None = None
        if isinstance(declared, list):
            non_null = [t for t in declared if isinstance(t, str) and t != "null"]
            nullable = nullable or "null" in declared
            type_name = non_null[0] if non_null else None
            types = non_null if len(non_null) > 1 else None
        elif isinstance(declared, str):
            type_name = declared

        properties_raw = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
        if type_name is None:
            if properties_raw or "additionalProperties" in schema:
                type_name = "object"
            elif "items" in schema:
                type_name = "array"

        required_raw = schema.get("required")
        required = [r for r in required_raw if isinstance(r, str)] if isinstance(required_raw, list) else []

        node = SchemaNode(
            type=type_name,
            types=types,
            format=schema.get("format") if isinstance(schema.get("format"), str) else None,
            description=schema.get("description") if isinstance(schema.get("description"), str) else None,
            nullable=nullable,
            read_only=schema.get("readOnly") is True,
            write_only=schema.get("writeOnly") is True,
            deprecated=schema.get("deprecated") is True,
            enum=list(schema["enum"]) if isinstance(schema.get("enum"), list) else None,
            default=schema.get("default"),
            example=schema.get("example"),
            minimum=_number(schema.get("minimum")),
            maximum=_number(schema.get("maximum")),
            exclusive_minimum=self._exclusive(schema.get("exclusiveMinimum")),
            exclusive_maximum=self._exclusive(schema.get("exclusiveMaximum")),
            multiple_of=_number(schema.get("multipleOf")),
            min_length=_integer(schema.get("minLength")),
            max_length=_integer(schema.get("maxLength")),
            pattern=schema.get("pattern") if isinstance(schema.get("pattern"), str) else None,
            min_items=_integer(schema.get("minItems")),
            max_items=_integer(schema.get("maxItems")),
            unique_items=schema.get("uniqueItems") if isinstance(schema.get("uniqueItems"), bool) else None,
            required_fields=required,
            extensions={k: v for k, v in schema.items() if isinstance(k, str) and k.startswith("x-")},
        )

        for prop_name, prop_schema in properties_raw.items():
            node.properties[str(prop_name)] = self.analyse(prop_schema, depth + 1, stack)

        if "items" in schema:
            node.items = self.analyse(schema["items"], depth + 1, stack)

        additional = schema.get("additionalProperties")
        if isinstance(additional, bool):
            node.additional_properties = additional
        elif isinstance(additional, dict):
            node.additional_properties = self.analyse(additional, depth + 1, stack)

        for keyword, attr in (("allOf", "all_of"), ("oneOf", "one_of"), ("anyOf", "any_of")):
            members = schema.get(keyword)
            if isinstance(members, list):
                setattr(node, attr, [self.analyse(m, depth + 1, stack) for m in members])

        self._merge_all_of(node)
        if any(v.type == "null" for v in node.one_of + node.any_of):
            node.nullable = True

        discriminator = schema.get("discriminator")
        if isinstance(discriminator, dict) and isinstance(discriminator.get("propertyName"), str):
            node.discriminator = discriminator["propertyName"]
        return node

    @staticmethod
    def _exclusive(value: Any) -> bool | float | None:
        if isinstance(value, bool):
            return value
        return _number(value)

    @staticmethod
    def _merge_all_of(node: SchemaNode) -> None:
        """Merge ``allOf`` members into the node (own definitions win)."""
        for member in node.all_of:
            for prop_name, prop in member.properties.items():
                node.properties.setdefault(prop_name, prop)
            for required in member.required_fields:
                if required not in node.required_fields:
                    node.required_fields.append(required)
            if node.type is None and member.type is not None:
                node.type = member.type
            if node.items is None and member.items is not None:
                node.items = member.items


# ---------------------------------------------------------------------------
# Flattening
# ---------------------------------------------------------------------------
def flatten_fields(node: SchemaNode | None, max_depth: int = 12) -> list[FlatField]:
    """Flatten a schema into dotted field paths.

    Arrays add ``[]`` to the path (``items[].product_id``). Properties of
    ``oneOf``/``anyOf`` variants are included but never marked required.
    """
    fields: list[FlatField] = []
    if node is None:
        return fields

    def emit(path: str, name: str, prop: SchemaNode, required: bool) -> None:
        ident = parse_identifier_name(name)
        item_type = prop.items.type if prop.type == "array" and prop.items is not None else None
        fields.append(
            FlatField(
                path=path,
                name=name,
                type=prop.type,
                item_type=item_type,
                format=prop.format or (prop.items.format if prop.items is not None else None),
                required=required,
                nullable=prop.nullable,
                read_only=prop.read_only,
                write_only=prop.write_only,
                in_array="[]" in path,
                identifier_entity=ident.entity if ident else None,
                is_generic_identifier=bool(ident and ident.is_generic),
            )
        )

    def walk(current: SchemaNode, path: str, required_ctx: bool, depth: int) -> None:
        if depth > max_depth or current.circular or current.unresolved:
            return
        for prop_name, prop in current.properties.items():
            child_path = f"{path}.{prop_name}" if path else prop_name
            required = required_ctx and prop_name in current.required_fields
            emit(child_path, prop_name, prop, required)
            walk(prop, child_path, required, depth + 1)
        if current.type == "array" and current.items is not None:
            item = current.items
            if item.properties or item.one_of or item.any_of:
                walk(item, f"{path}[]", required_ctx, depth + 1)
        for variant in current.one_of + current.any_of:
            walk(variant, path, False, depth + 1)

    walk(node, "", True, 0)
    return fields


def iter_ref_names(node: SchemaNode | None) -> set[str]:
    """All component names referenced anywhere inside ``node``."""
    found: set[str] = set()
    stack = [node] if node is not None else []
    seen: set[int] = set()
    while stack:
        current = stack.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        if current.ref_name and current.ref and current.ref.startswith("#/components/schemas/"):
            found.add(current.ref_name)
        stack.extend(current.properties.values())
        if current.items is not None:
            stack.append(current.items)
        if isinstance(current.additional_properties, SchemaNode):
            stack.append(current.additional_properties)
        stack.extend(current.all_of + current.one_of + current.any_of)
    return found


# ---------------------------------------------------------------------------
# Catalogue
# ---------------------------------------------------------------------------
def build_schema_catalogue(
    spec: dict, endpoints: list[EndpointInfo], analyser: SchemaAnalyser
) -> list[SchemaCatalogueEntry]:
    """Build the schema catalogue: reusable components, request bodies and responses."""
    entries: list[SchemaCatalogueEntry] = []

    used_by: dict[str, list[str]] = {}
    for ep in endpoints:
        nodes: list[SchemaNode | None] = [p.schema_node for p in ep.parameters]
        if ep.request_body:
            nodes.extend(ep.request_body.content.values())
        for response in ep.responses:
            nodes.extend(response.content.values())
        names: set[str] = set()
        for n in nodes:
            names |= iter_ref_names(n)
        for name in names:
            used_by.setdefault(name, []).append(ep.operation_key)

    components = spec.get("components") if isinstance(spec.get("components"), dict) else {}
    schemas = components.get("schemas") if isinstance(components.get("schemas"), dict) else {}
    for name, raw in schemas.items():
        node = analyser.analyse_component(str(name))
        entries.append(
            SchemaCatalogueEntry(
                schema_id=f"component:{name}",
                kind="component",
                name=str(name),
                schema_node=node,
                raw_definition=raw if isinstance(raw, dict) else None,
                used_by=sorted(set(used_by.get(str(name), []))),
                fields=flatten_fields(node, analyser.max_depth),
            )
        )

    for ep in endpoints:
        if ep.request_body:
            for media_type, node in ep.request_body.content.items():
                if node is None:
                    continue
                entries.append(
                    SchemaCatalogueEntry(
                        schema_id=f"request:{ep.operation_key}:{media_type}",
                        kind="request_body",
                        operation_key=ep.operation_key,
                        operation_id=ep.operation_id,
                        media_type=media_type,
                        schema_node=node,
                        fields=flatten_fields(node, analyser.max_depth),
                    )
                )
        for response in ep.responses:
            for media_type, node in response.content.items():
                if node is None:
                    continue
                entries.append(
                    SchemaCatalogueEntry(
                        schema_id=f"response:{ep.operation_key}:{response.status_code}:{media_type}",
                        kind="response",
                        operation_key=ep.operation_key,
                        operation_id=ep.operation_id,
                        status_code=response.status_code,
                        media_type=media_type,
                        schema_node=node,
                        fields=flatten_fields(node, analyser.max_depth),
                    )
                )
    return entries
