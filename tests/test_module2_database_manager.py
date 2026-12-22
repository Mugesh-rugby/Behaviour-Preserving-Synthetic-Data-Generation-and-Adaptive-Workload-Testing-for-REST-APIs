"""Tests for app.module2_synthetic_data.database_manager (SQLite stands in for
PostgreSQL in this sandbox; see docs/module2_documentation.md)."""
from __future__ import annotations

import pandas as pd
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.module2_synthetic_data.config import GenerationConfig
from app.module2_synthetic_data.database_manager import create_schema, write_tables
from app.module2_synthetic_data.synthetic_generator import generate_dataset


def test_schema_created_with_all_entity_tables(relational_model, tmp_path) -> None:  # type: ignore[no-untyped-def]
    engine, metadata = create_schema(f"sqlite:///{tmp_path}/t.db", relational_model)
    assert set(metadata.tables) == set(relational_model.entities)


def test_generated_data_writes_and_round_trips(relational_model, tmp_path) -> None:  # type: ignore[no-untyped-def]
    config = GenerationConfig.from_profile_name("small", seed=1, output_dir=tmp_path)
    dataset = generate_dataset(relational_model, config)
    engine, metadata = create_schema(f"sqlite:///{tmp_path}/t.db", relational_model)
    written = write_tables(engine, metadata, relational_model, {n: dataset.get_dataframe(n) for n in dataset.entity_names})
    assert written == dataset.summary()
    with engine.connect() as conn:
        count = conn.execute(text('SELECT COUNT(*) FROM "order"')).scalar()
        assert count == dataset.row_count("order")


def test_database_enforces_referential_integrity(relational_model, tmp_path) -> None:  # type: ignore[no-untyped-def]
    """An invalid foreign-key reference must be rejected by the database itself,
    not merely flagged after the fact by the quality report."""
    config = GenerationConfig.from_profile_name("small", seed=1, output_dir=tmp_path)
    dataset = generate_dataset(relational_model, config)
    engine, metadata = create_schema(f"sqlite:///{tmp_path}/t.db", relational_model)
    tables = {n: dataset.get_dataframe(n) for n in dataset.entity_names}
    tables["order"] = tables["order"].copy()
    tables["order"].loc[0, "user_id"] = 999_999_999  # no such user

    with pytest.raises(IntegrityError):
        write_tables(engine, metadata, relational_model, tables)


def test_no_rows_written_for_empty_table(relational_model, tmp_path) -> None:  # type: ignore[no-untyped-def]
    engine, metadata = create_schema(f"sqlite:///{tmp_path}/t.db", relational_model)
    tables = {name: pd.DataFrame() for name in relational_model.entities}
    written = write_tables(engine, metadata, relational_model, tables)
    assert all(v == 0 for v in written.values())
