"""End-to-end integration tests: Module 1 output -> Module 2 pipeline -> Module 3 interface."""
from __future__ import annotations

from app.module2_synthetic_data import build_model
from app.module2_synthetic_data.config import GenerationConfig
from app.module2_synthetic_data.integrity_validator import validate_dataset
from app.module2_synthetic_data.synthetic_generator import generate_dataset


def test_build_model_convenience_function(module1_result) -> None:  # type: ignore[no-untyped-def]
    model = build_model(module1_result)
    assert set(model.entities) == {"user", "product", "cart_item", "order", "order_item"}


def test_build_model_from_file(tmp_path) -> None:  # type: ignore[no-untyped-def]
    import yaml

    from app.core.config import Settings
    from app.module1_spec_analyser.exporter import result_to_json
    from app.module1_spec_analyser.pipeline import analyse_spec

    spec = yaml.safe_load((__import__("pathlib").Path(__file__).parent.parent / "sample_specs" / "ecommerce_api.yaml").read_text())
    result = analyse_spec(spec, Settings())
    path = tmp_path / "m1.json"
    path.write_text(result_to_json(result))
    model = build_model(str(path))
    assert "order" in model.entities


def test_full_pipeline_perfect_quality(relational_model, tmp_path) -> None:  # type: ignore[no-untyped-def]
    config = GenerationConfig.from_profile_name("medium", seed=2024, output_dir=tmp_path)
    dataset = generate_dataset(relational_model, config)
    report = validate_dataset(dataset, relational_model)
    assert report.overall_primary_key_uniqueness_rate == 1.0
    assert report.overall_referential_integrity_rate == 1.0
    assert report.overall_required_field_completeness == 1.0
    assert report.overall_schema_compliance_rate >= 0.95


def test_module3_can_consume_generated_ids_for_a_real_workflow(relational_model, tmp_path) -> None:  # type: ignore[no-untyped-def]
    """Demonstrates the exact bridge Module 3 needs: Module 1's dependency edge
    'POST /orders -> GET /orders/{order_id}' says the order id flows from the create
    response into the path parameter; Module 2 must be able to supply a real, valid
    value for that path parameter from its generated data."""
    config = GenerationConfig.from_profile_name("small", seed=1, output_dir=tmp_path)
    dataset = generate_dataset(relational_model, config)

    order_id = dataset.sample_id("order")
    assert order_id in dataset.get_dataframe("order")["id"].tolist()
    simulated_path = f"/orders/{order_id}"
    assert str(order_id) in simulated_path

    # and the many-to-many bridge (an order's actual product ids) is reachable too:
    order_items = dataset.get_dataframe("order_item")
    products_in_order = order_items.loc[order_items["order_id"] == order_id, "product_id"].tolist()
    assert all(pid in dataset.get_dataframe("product")["id"].tolist() for pid in products_in_order)
