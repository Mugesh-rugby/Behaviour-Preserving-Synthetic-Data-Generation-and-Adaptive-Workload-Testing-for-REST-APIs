"""Tests for app.module2_synthetic_data.synthetic_generator.

Covers: valid generation, different dataset sizes, reproducibility with the
same seed, empty datasets, and invalid-foreign-key handling (a dangling
parent reference must fail loudly, not silently produce an orphan).
"""
from __future__ import annotations

import pytest

from app.module2_synthetic_data.config import GenerationConfig
from app.module2_synthetic_data.synthetic_generator import GenerationError, generate_dataset


def test_generates_all_entities_with_requested_counts(relational_model, tmp_path) -> None:  # type: ignore[no-untyped-def]
    config = GenerationConfig.from_profile_name("small", seed=1, entity_counts={"user": 7, "product": 5}, output_dir=tmp_path)
    dataset = generate_dataset(relational_model, config)
    assert dataset.row_count("user") == 7
    assert dataset.row_count("product") == 5


def test_different_dataset_size_profiles(relational_model, tmp_path) -> None:  # type: ignore[no-untyped-def]
    small = generate_dataset(relational_model, GenerationConfig.from_profile_name("small", seed=1, output_dir=tmp_path))
    medium = generate_dataset(relational_model, GenerationConfig.from_profile_name("medium", seed=1, output_dir=tmp_path))
    assert small.row_count("user") < medium.row_count("user")


def test_reproducibility_with_same_seed(relational_model, tmp_path) -> None:  # type: ignore[no-untyped-def]
    config = GenerationConfig.from_profile_name("small", seed=99, output_dir=tmp_path)
    first = generate_dataset(relational_model, config)
    second = generate_dataset(relational_model, config)
    for name in first.entity_names:
        assert first.get_dataframe(name).equals(second.get_dataframe(name))


def test_different_seed_produces_different_data(relational_model, tmp_path) -> None:  # type: ignore[no-untyped-def]
    a = generate_dataset(relational_model, GenerationConfig.from_profile_name("small", seed=1, output_dir=tmp_path))
    b = generate_dataset(relational_model, GenerationConfig.from_profile_name("small", seed=2, output_dir=tmp_path))
    assert not a.get_dataframe("user")["email"].equals(b.get_dataframe("user")["email"])


def test_every_foreign_key_resolves_to_an_existing_parent_row(relational_model, tmp_path) -> None:  # type: ignore[no-untyped-def]
    config = GenerationConfig.from_profile_name("medium", seed=5, output_dir=tmp_path)
    dataset = generate_dataset(relational_model, config)
    orders, users = dataset.get_dataframe("order"), dataset.get_dataframe("user")
    assert orders["user_id"].isin(users["id"]).all()
    order_items, products = dataset.get_dataframe("order_item"), dataset.get_dataframe("product")
    assert order_items["product_id"].isin(products["id"]).all()
    assert order_items["order_id"].isin(orders["id"]).all()


def test_every_order_has_at_least_one_item(relational_model, tmp_path) -> None:  # type: ignore[no-untyped-def]
    config = GenerationConfig.from_profile_name("small", seed=3, output_dir=tmp_path)
    dataset = generate_dataset(relational_model, config)
    order_items = dataset.get_dataframe("order_item")
    assert set(dataset.get_dataframe("order")["id"]) <= set(order_items["order_id"])


def test_primary_keys_are_unique(relational_model, tmp_path) -> None:  # type: ignore[no-untyped-def]
    config = GenerationConfig.from_profile_name("medium", seed=11, output_dir=tmp_path)
    dataset = generate_dataset(relational_model, config)
    for name in dataset.entity_names:
        pk = relational_model.entities[name].primary_key
        df = dataset.get_dataframe(name)
        assert df[pk].is_unique


def test_required_fields_are_never_null(relational_model, tmp_path) -> None:  # type: ignore[no-untyped-def]
    config = GenerationConfig.from_profile_name("medium", seed=4, output_dir=tmp_path)
    dataset = generate_dataset(relational_model, config)
    for name, entity in relational_model.entities.items():
        df = dataset.get_dataframe(name)
        for f in entity.fields:
            if f.required:
                assert df[f.name].notna().all(), f"{name}.{f.name} has a null required value"


def test_optional_fields_sometimes_null_and_sometimes_filled(relational_model, tmp_path) -> None:  # type: ignore[no-untyped-def]
    config = GenerationConfig.from_profile_name("large", seed=4, output_dir=tmp_path, entity_counts={"product": 500})
    dataset = generate_dataset(relational_model, config)
    stock = dataset.get_dataframe("product")["stock"]
    assert stock.isna().any()
    assert stock.notna().any()


def test_empty_dataset_requested_produces_no_rows_but_no_crash(relational_model, tmp_path) -> None:  # type: ignore[no-untyped-def]
    config = GenerationConfig.from_profile_name("small", seed=1, output_dir=tmp_path,
                                                 entity_counts={"user": 0, "product": 0, "cart_item": 0, "order": 0})
    dataset = generate_dataset(relational_model, config)
    assert dataset.row_count("user") == 0
    assert dataset.row_count("order") == 0
    assert dataset.row_count("order_item") == 0  # no parents -> no children, not a crash


def test_child_entity_without_any_parent_rows_raises_generation_error(relational_model, tmp_path) -> None:  # type: ignore[no-untyped-def]
    config = GenerationConfig.from_profile_name("small", seed=1, output_dir=tmp_path, entity_counts={"product": 0})
    with pytest.raises(GenerationError):
        generate_dataset(relational_model, config)


def test_dataset_interface_helpers(relational_model, tmp_path) -> None:  # type: ignore[no-untyped-def]
    config = GenerationConfig.from_profile_name("small", seed=1, output_dir=tmp_path)
    dataset = generate_dataset(relational_model, config)
    assert dataset.sample_id("user") in dataset.get_ids("user")
    with pytest.raises(KeyError):
        dataset.get_dataframe("no_such_entity")
