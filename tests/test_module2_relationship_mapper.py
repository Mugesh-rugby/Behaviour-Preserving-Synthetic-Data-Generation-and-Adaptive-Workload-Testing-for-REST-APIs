"""Tests for app.module2_synthetic_data.relationship_mapper."""
from __future__ import annotations

from app.module2_synthetic_data.models import AmbiguousRelationship, RelationalModel


def _rel(model, from_entity, to_entity):  # type: ignore[no-untyped-def]
    return next((r for r in model.relationships if r.from_entity == from_entity and r.to_entity == to_entity), None)


def test_one_to_many_order_to_user_corroborated_by_api_dependency(relational_model) -> None:  # type: ignore[no-untyped-def]
    rel = _rel(relational_model, "order", "user")
    assert rel is not None
    assert rel.kind == "one_to_many"
    assert rel.is_corroborated() is True
    assert rel.api_evidence.evidence_kind == "inferred"
    assert 0.0 < rel.api_evidence.confidence_score <= 1.0


def test_cart_item_to_product_corroborated(relational_model) -> None:  # type: ignore[no-untyped-def]
    rel = _rel(relational_model, "cart_item", "product")
    assert rel is not None
    assert rel.is_corroborated() is True


def test_structural_order_item_to_order_relationship(relational_model) -> None:  # type: ignore[no-untyped-def]
    rel = _rel(relational_model, "order_item", "order")
    assert rel is not None
    assert rel.basis == "schema_structure"
    assert rel.is_corroborated() is False  # structural, not from Module 1's dependency graph


def test_order_item_to_product_relationship_present(relational_model) -> None:  # type: ignore[no-untyped-def]
    rel = _rel(relational_model, "order_item", "product")
    assert rel is not None


def test_many_to_many_order_product_via_order_item(relational_model) -> None:  # type: ignore[no-untyped-def]
    m2m = next((r for r in relational_model.relationships if r.kind == "many_to_many"), None)
    assert m2m is not None
    assert {m2m.from_entity, m2m.to_entity} == {"order", "product"}
    assert m2m.via_entity == "order_item"


def test_no_relationship_is_ever_claimed_as_a_confirmed_database_constraint(relational_model) -> None:  # type: ignore[no-untyped-def]
    # basis values must always be one of the explicit, honest categories - never "confirmed"
    allowed = {"schema_naming", "schema_naming+api_dependency", "schema_structure", "schema_structure+schema_naming"}
    for rel in relational_model.relationships:
        assert rel.basis in allowed


# --- Ambiguous relationships -----------------------------------------------------------
def test_cart_item_user_ownership_flagged_as_ambiguous_not_fabricated(relational_model) -> None:  # type: ignore[no-untyped-def]
    cart_ambiguous = [a for a in relational_model.ambiguous if a.entity == "cart_item"]
    assert cart_ambiguous, "expected cart_item's missing link to user to be flagged"
    assert "user" in cart_ambiguous[0].candidates
    # and, crucially, no fabricated cart_item -> user relationship was created
    assert _rel(relational_model, "cart_item", "user") is None


def test_unmatched_fk_shaped_field_is_ambiguous_not_fabricated() -> None:
    from app.models.api_models import (
        AnalysisMeta, AnalysisOptions, AnalysisResult, ApiMetadata, ApiSummary, EndpointInfo,
        OperationSecurity, ResponseInfo, SchemaCatalogueEntry, SchemaNode, SourceInfo, ValidationReport, ValidationStatus,
    )
    from app.module2_synthetic_data.entity_mapper import build_entity_candidates
    from app.module2_synthetic_data.relationship_mapper import map_relationships

    widget_schema = SchemaNode(type="object", properties={
        "id": SchemaNode(type="integer", read_only=True),
        "gadget_id": SchemaNode(type="integer"),  # looks like a FK to an entity that doesn't exist
    }, required_fields=["id"])
    # Module 1 copies ref/ref_name onto a response schema when it was reached via $ref;
    # simulate that here (an inline schema, as above without this, cannot be matched back
    # to its component by name, which is realistic but not what this test wants to exercise).
    response_schema = widget_schema.model_copy(update={"ref": "#/components/schemas/Widget", "ref_name": "Widget"})
    endpoint = EndpointInfo(
        operation_key="POST /widgets", operation_id="createWidget", path="/widgets", method="POST",
        operation_kind="create", security=OperationSecurity(mode="none", auth_required=False),
        responses=[ResponseInfo(status_code="201", content={"application/json": response_schema})],
    )
    result = AnalysisResult(
        contract_name="module1.api_model", contract_version="1.0.0",
        meta=AnalysisMeta(analysis_id="x", generated_at="2026-01-01T00:00:00+00:00", processing_time_ms=1.0,
                           analyser_version="1.0.0", analysis_performed=True, source=SourceInfo(),
                           options=AnalysisOptions(min_dependency_confidence=0.3)),
        summary=ApiSummary(validation_status=ValidationStatus.VALID),
        api_metadata=ApiMetadata(), validation=ValidationReport(status=ValidationStatus.VALID, is_valid=True),
        schemas=[SchemaCatalogueEntry(schema_id="component:Widget", kind="component", name="Widget", schema_node=widget_schema)],
        endpoints=[endpoint],
    )
    model = build_entity_candidates(result)
    map_relationships(model, result)
    assert model.relationships == []
    assert any(a.entity == "widget" and "gadget" in a.note for a in model.ambiguous)
