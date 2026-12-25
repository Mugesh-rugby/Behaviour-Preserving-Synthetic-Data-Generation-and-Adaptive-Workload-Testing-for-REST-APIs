from __future__ import annotations

from pathlib import Path

import pytest

from app.core.config import Settings

from .conftest_module2 import *  # noqa: F401,F403 - re-export Module 2 fixtures
from .conftest_module3 import *  # noqa: F401,F403 - re-export Module 3 fixtures

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_DIR = REPO_ROOT / "sample_specs"


@pytest.fixture()
def settings() -> Settings:
    return Settings(allowed_spec_dirs=(SAMPLE_DIR,))


@pytest.fixture()
def ecommerce_yaml_bytes() -> bytes:
    return (SAMPLE_DIR / "ecommerce_api.yaml").read_bytes()


@pytest.fixture()
def ecommerce_json_bytes() -> bytes:
    return (SAMPLE_DIR / "ecommerce_api.json").read_bytes()


@pytest.fixture()
def invalid_yaml_bytes() -> bytes:
    return (SAMPLE_DIR / "invalid_api.yaml").read_bytes()


@pytest.fixture()
def ecommerce_spec(ecommerce_yaml_bytes: bytes) -> dict:
    import yaml

    return yaml.safe_load(ecommerce_yaml_bytes)
