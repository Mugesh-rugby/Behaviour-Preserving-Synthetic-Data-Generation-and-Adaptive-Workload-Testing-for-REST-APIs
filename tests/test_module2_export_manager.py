"""Tests for app.module2_synthetic_data.export_manager."""
from __future__ import annotations

import json

from app.module2_synthetic_data.config import GenerationConfig
from app.module2_synthetic_data.export_manager import dataset_to_dict, export_csv, export_json, export_quality_report
from app.module2_synthetic_data.integrity_validator import validate_dataset
from app.module2_synthetic_data.synthetic_generator import generate_dataset


def test_csv_export_one_file_per_entity(relational_model, tmp_path) -> None:  # type: ignore[no-untyped-def]
    dataset = generate_dataset(relational_model, GenerationConfig.from_profile_name("small", seed=1, output_dir=tmp_path))
    written = export_csv(dataset, tmp_path / "csv_out")
    assert set(written) == set(relational_model.entities)
    import pandas as pd

    df = pd.read_csv(written["order"])
    assert len(df) == dataset.row_count("order")


def test_csv_export_blocks_path_traversal(relational_model, tmp_path) -> None:  # type: ignore[no-untyped-def]
    dataset = generate_dataset(relational_model, GenerationConfig.from_profile_name("small", seed=1, output_dir=tmp_path))
    out_dir = tmp_path / "safe"
    written = export_csv(dataset, out_dir)
    for path in written.values():
        assert out_dir.resolve() in path.parents


def test_json_export_contains_entities_relationships_and_ambiguities(relational_model, tmp_path) -> None:  # type: ignore[no-untyped-def]
    dataset = generate_dataset(relational_model, GenerationConfig.from_profile_name("small", seed=1, output_dir=tmp_path))
    path = export_json(dataset, relational_model, tmp_path / "dataset.json")
    data = json.loads(path.read_text())
    assert set(data["entities"]) == set(relational_model.entities)
    assert len(data["entities"]["order"]["records"]) == dataset.row_count("order")
    assert data["relationships"]
    assert data["ambiguous_relationships"]
    assert data["excluded_schemas"]


def test_dataset_to_dict_is_json_serialisable(relational_model, tmp_path) -> None:  # type: ignore[no-untyped-def]
    dataset = generate_dataset(relational_model, GenerationConfig.from_profile_name("small", seed=1, output_dir=tmp_path))
    text = json.dumps(dataset_to_dict(dataset, relational_model), default=str)
    assert '"contract_name": "module2.synthetic_dataset"' in text


def test_quality_report_export(relational_model, tmp_path) -> None:  # type: ignore[no-untyped-def]
    dataset = generate_dataset(relational_model, GenerationConfig.from_profile_name("small", seed=1, output_dir=tmp_path))
    report = validate_dataset(dataset, relational_model)
    path = export_quality_report(report, tmp_path / "report.md")
    assert "Schema compliance" in path.read_text()
