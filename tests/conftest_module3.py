from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.module2_synthetic_data.config import GenerationConfig
from app.module2_synthetic_data.export_manager import dataset_to_dict
from app.module2_synthetic_data.synthetic_generator import generate_dataset
from app.module3_behaviour_engine.api_client import ApiClient
from app.module3_behaviour_engine.config import SimulationConfig
from app.module3_behaviour_engine.dependency_processor import build_dependency_graph
from app.module3_behaviour_engine.input_loader import DatasetSource

from tests.support.mock_ecommerce_api import VALID_API_KEY, create_app

TEST_API_KEY = VALID_API_KEY


@pytest.fixture()
def dependency_graph(module1_result):
    return build_dependency_graph(module1_result)


@pytest.fixture()
def mock_app():
    return create_app()


@pytest.fixture()
def mock_test_client(mock_app):
    with TestClient(mock_app, base_url="http://test") as client:
        yield client


@pytest.fixture()
def mock_api_client(mock_test_client):
    with ApiClient(client=mock_test_client) as client:
        yield client


@pytest.fixture()
def simulation_config() -> SimulationConfig:
    config = SimulationConfig(base_url="http://test", api_key=TEST_API_KEY, seed=42)
    for persona in config.personas:
        persona.think_time_min_seconds = 0.0
        persona.think_time_max_seconds = 0.0  # no real sleeping in tests
    return config


@pytest.fixture()
def small_dataset_source(relational_model) -> DatasetSource:
    """A real, freshly-generated Module 2 dataset (small profile), wrapped exactly
    as ``load_dataset_source`` would wrap Module 2's own JSON export - used to
    exercise Module 3's dataset-consumption path with genuine generated rows."""
    gen_config = GenerationConfig.from_profile_name("small", seed=7)
    dataset = generate_dataset(relational_model, gen_config)
    raw = dataset_to_dict(dataset, relational_model)
    records = {name: entity["records"] for name, entity in raw["entities"].items()}
    primary_keys = {
        name: [entity["primary_key"]]
        for name, entity in raw["entities"].items()
        if entity.get("primary_key")
    }
    foreign_keys = [
        {
            "entity": relation["from_entity"],
            "field": relation["fk_field"],
            "target_entity": relation["to_entity"],
            "target_field": primary_keys.get(relation["to_entity"], ["id"])[0],
        }
        for relation in raw["relationships"]
    ]
    return DatasetSource(
        records,
        source_path="generated Module 2 test dataset",
        source_format="json",
        profile=raw["generation_meta"]["profile"],
        seed=raw["generation_meta"]["seed"],
        primary_keys=primary_keys,
        foreign_keys=foreign_keys,
    )
