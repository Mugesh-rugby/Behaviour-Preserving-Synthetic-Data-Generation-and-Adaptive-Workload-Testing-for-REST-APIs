"""Tests for app.module2_synthetic_data.integrity_validator — these check the
*checker itself* against hand-built, deliberately broken DataFrames, so a bug
in generation would never mask a bug in validation (or vice versa)."""
from __future__ import annotations

import pandas as pd

from app.module2_synthetic_data.config import GenerationConfig
from app.module2_synthetic_data.integrity_validator import validate_dataset
from app.module2_synthetic_data.models import EntityKind, EntitySpec, FieldRole, FieldSpec, RelationalModel
from app.module2_synthetic_data.synthetic_generator import GeneratedDataset, generate_dataset
from app.module2_synthetic_data.value_generators import GenerationStats


def _two_entity_model() -> RelationalModel:
    parent = EntitySpec(name="parent", kind=EntityKind.ROOT, source_schema="Parent", primary_key="id", fields=[
        FieldSpec(name="id", type="integer", required=True, role=FieldRole.PRIMARY_KEY),
        FieldSpec(name="label", type="string", required=True),
    ])
    child = EntitySpec(name="child", kind=EntityKind.ROOT, source_schema="Child", primary_key="id", fields=[
        FieldSpec(name="id", type="integer", required=True, role=FieldRole.PRIMARY_KEY),
        FieldSpec(name="parent_id", type="integer", required=True, role=FieldRole.FOREIGN_KEY, references_entity="parent"),
        FieldSpec(name="score", type="number", required=True, minimum=0, maximum=10),
    ])
    model = RelationalModel(source_api_title="test")
    model.entities = {"parent": parent, "child": child}
    return model


def test_valid_dataset_scores_perfectly(relational_model, tmp_path) -> None:  # type: ignore[no-untyped-def]
    config = GenerationConfig.from_profile_name("small", seed=1, output_dir=tmp_path)
    dataset = generate_dataset(relational_model, config)
    report = validate_dataset(dataset, relational_model)
    assert report.overall_primary_key_uniqueness_rate == 1.0
    assert report.overall_referential_integrity_rate == 1.0
    assert report.overall_required_field_completeness == 1.0


def test_duplicate_primary_key_is_detected() -> None:
    model = _two_entity_model()
    tables = {
        "parent": pd.DataFrame({"id": [1, 1, 2], "label": ["a", "b", "c"]}),  # duplicate id=1
        "child": pd.DataFrame({"id": [1, 2], "parent_id": [1, 2], "score": [1.0, 2.0]}),
    }
    dataset = GeneratedDataset(model, tables, GenerationStats(), GenerationConfig())
    report = validate_dataset(dataset, model)
    assert report.entities["parent"].primary_key_uniqueness_rate < 1.0


def test_invalid_foreign_key_reference_is_detected() -> None:
    model = _two_entity_model()
    tables = {
        "parent": pd.DataFrame({"id": [1, 2], "label": ["a", "b"]}),
        "child": pd.DataFrame({"id": [1, 2], "parent_id": [1, 999], "score": [1.0, 2.0]}),  # 999 does not exist
    }
    dataset = GeneratedDataset(model, tables, GenerationStats(), GenerationConfig())
    report = validate_dataset(dataset, model)
    assert report.entities["child"].referential_integrity_rate == 0.5
    assert report.entities["child"].foreign_key_orphans["parent_id"] == 1


def test_missing_required_field_lowers_completeness() -> None:
    model = _two_entity_model()
    tables = {
        "parent": pd.DataFrame({"id": [1, 2], "label": ["a", None]}),  # required field missing
        "child": pd.DataFrame({"id": [1], "parent_id": [1], "score": [1.0]}),
    }
    dataset = GeneratedDataset(model, tables, GenerationStats(), GenerationConfig())
    report = validate_dataset(dataset, model)
    assert report.entities["parent"].required_field_completeness == 0.5


def test_out_of_range_value_fails_schema_compliance() -> None:
    model = _two_entity_model()
    tables = {
        "parent": pd.DataFrame({"id": [1], "label": ["a"]}),
        "child": pd.DataFrame({"id": [1], "parent_id": [1], "score": [99.0]}),  # max is 10
    }
    dataset = GeneratedDataset(model, tables, GenerationStats(), GenerationConfig())
    report = validate_dataset(dataset, model)
    score_field = next(f for f in report.entities["child"].field_compliance if f.field == "score")
    assert score_field.rate == 0.0


def test_empty_entity_does_not_crash_and_scores_fully_compliant() -> None:
    model = _two_entity_model()
    tables = {"parent": pd.DataFrame({"id": [], "label": []}), "child": pd.DataFrame({"id": [], "parent_id": [], "score": []})}
    dataset = GeneratedDataset(model, tables, GenerationStats(), GenerationConfig())
    report = validate_dataset(dataset, model)
    assert report.entities["parent"].row_count == 0
    assert report.entities["parent"].schema_compliance_rate == 1.0


def test_markdown_report_is_well_formed(relational_model, tmp_path) -> None:  # type: ignore[no-untyped-def]
    config = GenerationConfig.from_profile_name("small", seed=1, output_dir=tmp_path)
    dataset = generate_dataset(relational_model, config)
    report = validate_dataset(dataset, relational_model)
    text = report.to_markdown()
    assert "Data Quality Report" in text
    assert "order_item" in text
