"""Shared fixtures for Module 2 tests. Imported by conftest.py (pytest only auto-loads
``conftest.py``, so this file's fixtures are re-exported there)."""
from __future__ import annotations

from pathlib import Path

import pytest

from app.models.api_models import AnalysisResult
from app.module1_spec_analyser.pipeline import analyse_spec
from app.module2_synthetic_data.config import GenerationConfig
from app.module2_synthetic_data.entity_mapper import build_entity_candidates
from app.module2_synthetic_data.relationship_mapper import map_relationships

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def module1_result() -> AnalysisResult:
    """Module 1's *actual* analysis of the bundled e-commerce sample (not a hand-written stub)."""
    import yaml

    from app.core.config import Settings

    spec = yaml.safe_load((REPO_ROOT / "sample_specs" / "ecommerce_api.yaml").read_text())
    return analyse_spec(spec, Settings())


@pytest.fixture()
def relational_model(module1_result: AnalysisResult):  # type: ignore[no-untyped-def]
    model = build_entity_candidates(module1_result)
    map_relationships(model, module1_result)
    return model


@pytest.fixture()
def gen_config(tmp_path: Path) -> GenerationConfig:
    return GenerationConfig.from_profile_name("small", seed=42, output_dir=tmp_path, db_url=f"sqlite:///{tmp_path}/test.db")
