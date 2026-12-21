"""Tests for app.module1_spec_analyser.schema_analyser.

Covers scenarios 7, 9 (nested schemas, reusable $ref schemas) and
allOf/oneOf/anyOf/nullable support.
"""
from __future__ import annotations

from app.module1_spec_analyser.ref_resolver import RefResolver
from app.module1_spec_analyser.schema_analyser import SchemaAnalyser, flatten_fields


def _analyser(spec: dict) -> SchemaAnalyser:
    return SchemaAnalyser(RefResolver(spec))


def test_ref_component_is_resolved_and_preserves_ref_name(ecommerce_spec: dict) -> None:
    node = _analyser(ecommerce_spec).analyse({"$ref": "#/components/schemas/Order"})
    assert node.ref_name == "Order"
    assert node.type == "object"
    assert set(node.required_fields) == {"id", "user_id", "status", "items", "total"}
    assert "shipping_address" in node.properties


def test_nested_object_and_array_of_refs(ecommerce_spec: dict) -> None:
    node = _analyser(ecommerce_spec).analyse({"$ref": "#/components/schemas/Order"})
    items = node.properties["items"]
    assert items.type == "array"
    assert items.items is not None
    assert items.items.ref_name == "OrderItemInput"
    assert "product_id" in items.items.properties
    address = node.properties["shipping_address"]
    assert address.ref_name == "Address"
    assert address.properties["postal_code"].pattern == "^[A-Za-z0-9 -]{3,10}$"


def test_constraints_are_preserved(ecommerce_spec: dict) -> None:
    node = _analyser(ecommerce_spec).analyse({"$ref": "#/components/schemas/Product"})
    price = node.properties["price"]
    assert price.minimum == 0
    assert price.format == "double"
    stock = node.properties["stock"]
    assert stock.nullable is True
    name = node.properties["name"]
    assert name.max_length == 200


def test_enum_values_preserved(ecommerce_spec: dict) -> None:
    node = _analyser(ecommerce_spec).analyse({"$ref": "#/components/schemas/OrderStatus"})
    assert node.enum == ["pending", "paid", "shipped", "delivered", "cancelled"]


def test_circular_reference_is_marked_not_infinite_loop() -> None:
    spec = {
        "components": {"schemas": {
            "Node": {"type": "object", "properties": {
                "value": {"type": "string"},
                "parent": {"$ref": "#/components/schemas/Node"},
            }},
        }}
    }
    node = _analyser(spec).analyse_component("Node")
    assert node.properties["parent"].circular is True
    assert node.properties["value"].type == "string"


def test_depth_limit_truncates_deep_nesting() -> None:
    schema: dict = {"type": "object", "properties": {}}
    cursor = schema
    for i in range(30):
        child: dict = {"type": "object", "properties": {}}
        cursor["properties"][f"level{i}"] = child
        cursor = child
    analyser = SchemaAnalyser(RefResolver({}), max_depth=5)
    node = analyser.analyse(schema)
    depth = 0
    current = node
    while current.properties:
        current = next(iter(current.properties.values()))
        depth += 1
        if depth > 20:
            break
    assert depth <= 7  # 5 + slack; must not have walked all 30 levels
    assert any(True for _ in [1])  # sanity


def test_unresolved_ref_is_marked() -> None:
    node = _analyser({"components": {"schemas": {}}}).analyse({"$ref": "#/components/schemas/Ghost"})
    assert node.unresolved is True
    assert node.ref_name == "Ghost"


def test_all_of_merges_properties_and_required() -> None:
    spec = {"components": {"schemas": {
        "Base": {"type": "object", "required": ["id"], "properties": {"id": {"type": "integer"}}},
        "Extended": {"allOf": [
            {"$ref": "#/components/schemas/Base"},
            {"type": "object", "required": ["name"], "properties": {"name": {"type": "string"}}},
        ]},
    }}}
    node = _analyser(spec).analyse_component("Extended")
    assert set(node.properties) == {"id", "name"}
    assert set(node.required_fields) == {"id", "name"}


def test_one_of_kept_as_variants_not_merged() -> None:
    spec = {"components": {"schemas": {
        "Cat": {"type": "object", "properties": {"meow": {"type": "boolean"}}},
        "Dog": {"type": "object", "properties": {"bark": {"type": "boolean"}}},
        "Pet": {"oneOf": [{"$ref": "#/components/schemas/Cat"}, {"$ref": "#/components/schemas/Dog"}]},
    }}}
    node = _analyser(spec).analyse_component("Pet")
    assert node.properties == {}
    assert {v.ref_name for v in node.one_of} == {"Cat", "Dog"}


def test_nullable_3_1_style_type_array() -> None:
    spec = {"components": {"schemas": {"X": {"type": ["string", "null"]}}}}
    node = _analyser(spec).analyse_component("X")
    assert node.type == "string"
    assert node.nullable is True


def test_flatten_fields_produces_array_path() -> None:
    analyser = _analyser.__wrapped__ if False else None  # noop to appease linters
    spec = {"components": {"schemas": {
        "Item": {"type": "object", "required": ["product_id"], "properties": {"product_id": {"type": "integer"}}},
        "Order": {"type": "object", "properties": {
            "id": {"type": "integer"},
            "items": {"type": "array", "items": {"$ref": "#/components/schemas/Item"}},
        }},
    }}}
    node = _analyser(spec).analyse_component("Order")
    fields = {f.path: f for f in flatten_fields(node)}
    assert "items[].product_id" in fields
    assert fields["items[].product_id"].in_array is True
    assert fields["items[].product_id"].identifier_entity == "product"
