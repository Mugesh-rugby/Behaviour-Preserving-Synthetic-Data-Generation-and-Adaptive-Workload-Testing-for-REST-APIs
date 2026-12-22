"""Tests for app.module2_synthetic_data.entity_mapper against the real e-commerce sample."""
from __future__ import annotations

from app.module2_synthetic_data.entity_mapper import build_entity_candidates
from app.module2_synthetic_data.models import EntityKind, FieldRole


def test_expected_entities_are_found(relational_model) -> None:  # type: ignore[no-untyped-def]
    assert set(relational_model.entities) == {"user", "product", "cart_item", "order", "order_item"}


def test_root_vs_child_classification(relational_model) -> None:  # type: ignore[no-untyped-def]
    assert relational_model.entities["user"].kind == EntityKind.ROOT
    assert relational_model.entities["order"].kind == EntityKind.ROOT
    assert relational_model.entities["order_item"].kind == EntityKind.CHILD
    assert relational_model.entities["order_item"].parent_entity == "order"


def test_natural_primary_keys_detected(relational_model) -> None:  # type: ignore[no-untyped-def]
    for name in ("user", "product", "cart_item", "order"):
        entity = relational_model.entities[name]
        assert entity.primary_key == "id"
        assert entity.primary_key_is_synthetic is False


def test_synthetic_primary_key_for_child_entity(relational_model) -> None:  # type: ignore[no-untyped-def]
    order_item = relational_model.entities["order_item"]
    assert order_item.primary_key_is_synthetic is True
    assert order_item.primary_key == "order_item_id"


def test_value_object_embedded_not_a_separate_entity(relational_model) -> None:  # type: ignore[no-untyped-def]
    order = relational_model.entities["order"]
    assert "shipping_address" in order.value_objects
    assert {f.name for f in order.value_objects["shipping_address"]} == {"street", "city", "postal_code", "country"}
    assert "address" not in relational_model.entities


def test_request_only_dtos_excluded(relational_model) -> None:  # type: ignore[no-untyped-def]
    for name in ("UserRegistration", "LoginRequest", "CreateOrderRequest", "UpdateOrderRequest", "AddCartItemRequest"):
        assert name in relational_model.excluded_schemas


def test_list_envelope_excluded(relational_model) -> None:  # type: ignore[no-untyped-def]
    assert "ProductList" in relational_model.excluded_schemas
    assert "wrapping" in relational_model.excluded_schemas["ProductList"]


def test_auth_token_response_excluded_as_transient(relational_model) -> None:  # type: ignore[no-untyped-def]
    assert "TokenResponse" in relational_model.excluded_schemas
    assert "token_response" not in relational_model.entities


def test_enum_schema_excluded(relational_model) -> None:  # type: ignore[no-untyped-def]
    assert "OrderStatus" in relational_model.excluded_schemas


def test_nested_array_field_removed_from_parent(relational_model) -> None:  # type: ignore[no-untyped-def]
    order = relational_model.entities["order"]
    assert "items" not in order.field_names()


def test_order_item_has_structural_and_naming_foreign_keys(relational_model) -> None:  # type: ignore[no-untyped-def]
    order_item = relational_model.entities["order_item"]
    fk_fields = {f.name: f.references_entity for f in order_item.fields if f.role == FieldRole.FOREIGN_KEY}
    assert fk_fields == {"order_id": "order", "product_id": "product"}


def test_generation_order_respects_dependencies(relational_model) -> None:  # type: ignore[no-untyped-def]
    order = relational_model.generation_order()
    assert order.index("user") < order.index("order")
    assert order.index("product") < order.index("order_item")
    assert order.index("order") < order.index("order_item")


# --- Unsupported / unusual schema shapes (scenario: unsupported data types) --------------
def test_non_object_component_is_excluded() -> None:
    from app.models.api_models import AnalysisResult, ApiMetadata, ApiSummary, SchemaCatalogueEntry, SchemaNode, ValidationReport, ValidationStatus
    from app.models.api_models import AnalysisMeta, AnalysisOptions, SourceInfo

    result = AnalysisResult(
        contract_name="module1.api_model", contract_version="1.0.0",
        meta=AnalysisMeta(analysis_id="x", generated_at="2026-01-01T00:00:00+00:00", processing_time_ms=1.0,
                           analyser_version="1.0.0", analysis_performed=True, source=SourceInfo(),
                           options=AnalysisOptions(min_dependency_confidence=0.3)),
        summary=ApiSummary(validation_status=ValidationStatus.VALID),
        api_metadata=ApiMetadata(), validation=ValidationReport(status=ValidationStatus.VALID, is_valid=True),
        schemas=[SchemaCatalogueEntry(schema_id="component:JustAString", kind="component", name="JustAString",
                                       schema_node=SchemaNode(type="string"))],
        endpoints=[],
    )
    model = build_entity_candidates(result)
    assert model.entities == {}
    assert "not an object schema" in model.excluded_schemas["JustAString"]
