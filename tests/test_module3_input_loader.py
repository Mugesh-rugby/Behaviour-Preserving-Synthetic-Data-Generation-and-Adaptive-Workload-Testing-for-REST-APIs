from __future__ import annotations

import json
import sqlite3

import pytest

from app.module2_synthetic_data.config import GenerationConfig
from app.module2_synthetic_data.database_manager import create_schema, write_tables
from app.module2_synthetic_data.export_manager import dataset_to_dict
from app.module2_synthetic_data.synthetic_generator import generate_dataset
from app.module3_behaviour_engine.input_loader import InputLoadError, load_dataset_source, load_module1_result


def test_module1_output_loads_correctly(module1_result):
    assert module1_result.meta.analysis_performed
    assert module1_result.endpoints


def test_module2_json_dataset_loads_correctly(relational_model, tmp_path):
    config = GenerationConfig.from_profile_name("small", seed=1)
    dataset = generate_dataset(relational_model, config)
    raw = dataset_to_dict(dataset, relational_model)
    path = tmp_path / "dataset.json"
    path.write_text(json.dumps(raw), encoding="utf-8")

    source = load_dataset_source(path)
    assert "user" in source.entity_names
    assert len(source.records("user")) == dataset.row_count("user")


def test_module2_sqlite_dataset_loads_correctly(relational_model, tmp_path):
    db_path = tmp_path / "m2.db"
    config = GenerationConfig.from_profile_name("small", seed=2, db_url=f"sqlite:///{db_path}")
    dataset = generate_dataset(relational_model, config)

    engine, metadata = create_schema(config.db_url, relational_model)
    tables = {name: dataset.get_dataframe(name) for name in dataset.entity_names}
    write_tables(engine, metadata, relational_model, tables)

    source = load_dataset_source(db_path)
    assert "product" in source.entity_names
    assert len(source.records("product")) == dataset.row_count("product")
    assert source.primary_keys["product"] == ["id"]
    assert any(fk["entity"] == "cart_item" and fk["field"] == "product_id" for fk in source.foreign_keys)
    assert source.validate_referential_integrity() == []
    assert source.source_format == "sqlite"


def test_sqlite_dataset_rejects_broken_foreign_key_reference(tmp_path):
    db_path = tmp_path / "broken.db"
    with sqlite3.connect(db_path) as connection:
        connection.execute("CREATE TABLE product (id INTEGER PRIMARY KEY)")
        connection.execute(
            "CREATE TABLE cart_item (id INTEGER PRIMARY KEY, product_id INTEGER REFERENCES product(id))"
        )
        connection.execute("INSERT INTO cart_item (id, product_id) VALUES (1, 999)")

    with pytest.raises(InputLoadError) as exc_info:
        load_dataset_source(db_path)
    assert exc_info.value.code == "DATASET_REFERENTIAL_INTEGRITY"


def test_dataset_record_selection_supports_repeatable_modes(small_dataset_source):
    from app.module3_behaviour_engine.input_loader import DatasetRecordSelector

    round_robin = DatasetRecordSelector(small_dataset_source, seed=5, mode="round_robin")
    first = round_robin.select_record("product")
    second = round_robin.select_record("product")
    assert first is not None and second is not None
    assert first.index == 0
    assert second.index == 1

    random_a = DatasetRecordSelector(small_dataset_source, seed=5, mode="random")
    random_b = DatasetRecordSelector(small_dataset_source, seed=5, mode="random")
    assert [random_a.select_record("product") for _ in range(5)] == [
        random_b.select_record("product") for _ in range(5)
    ]
    round_robin_targets = DatasetRecordSelector(small_dataset_source, seed=5, mode="round_robin")
    assert [round_robin_targets.select_live_index(5) for _ in range(3)] == [0, 1, 2]
    random_targets_a = DatasetRecordSelector(small_dataset_source, seed=9, mode="random")
    random_targets_b = DatasetRecordSelector(small_dataset_source, seed=9, mode="random")
    assert [random_targets_a.select_live_index(5) for _ in range(5)] == [
        random_targets_b.select_live_index(5) for _ in range(5)
    ]


def test_reusing_a_synthetic_user_template_keeps_registration_email_unique():
    from app.module3_behaviour_engine.input_loader import DatasetRecordSelector, DatasetSource

    source = DatasetSource({"user": [{"id": 1, "email": "sample@example.org", "name": "Sample"}]})
    selector = DatasetRecordSelector(source, seed=5)
    first = selector.select_record_for_fields("user", {"email", "name"})
    second = selector.select_record_for_fields("user", {"email", "name"})
    assert first is not None and second is not None
    assert first.record["email"] == "sample@example.org"
    assert second.record["email"] != first.record["email"]
    assert second.record["email"].startswith("sample+m3-")


def test_missing_dataset_file_raises_clear_error(tmp_path):
    with pytest.raises(InputLoadError) as exc_info:
        load_dataset_source(tmp_path / "does_not_exist.json")
    assert exc_info.value.code == "DATASET_FILE_NOT_FOUND"


def test_invalid_dataset_json_raises_clear_error(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(InputLoadError) as exc_info:
        load_dataset_source(path)
    assert exc_info.value.code == "INVALID_DATASET_JSON"


def test_wrong_contract_name_is_rejected(tmp_path):
    path = tmp_path / "dataset.json"
    path.write_text(json.dumps({"contract_name": "something.else", "entities": {}}), encoding="utf-8")
    with pytest.raises(InputLoadError) as exc_info:
        load_dataset_source(path)
    assert exc_info.value.code == "UNSUPPORTED_DATASET_CONTRACT"


def test_unsupported_dataset_extension_is_rejected(tmp_path):
    path = tmp_path / "dataset.txt"
    path.write_text("irrelevant", encoding="utf-8")
    with pytest.raises(InputLoadError) as exc_info:
        load_dataset_source(path)
    assert exc_info.value.code == "UNSUPPORTED_DATASET_FORMAT"


def test_module1_result_reused_not_reparsed(module1_result):
    """Module 3's input_loader must be Module 2's loader, not a second implementation."""
    from app.module2_synthetic_data.input_loader import load_module1_result as module2_loader
    from app.module3_behaviour_engine.input_loader import load_module1_result as module3_loader

    assert module3_loader is module2_loader
