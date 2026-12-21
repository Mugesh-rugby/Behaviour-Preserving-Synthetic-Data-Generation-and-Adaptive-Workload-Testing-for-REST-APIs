"""End-to-end tests of app.module1_spec_analyser.pipeline (Stage 11/12 integration)."""
from __future__ import annotations

import json

import yaml

from app.core.config import Settings
from app.models.api_models import ValidationStatus
from app.module1_spec_analyser.exporter import result_graphml, result_to_dict, write_outputs
from app.module1_spec_analyser.pipeline import analyse_spec


def test_full_pipeline_on_ecommerce_spec(ecommerce_spec: dict, settings: Settings) -> None:
    result = analyse_spec(ecommerce_spec, settings)
    assert result.meta.analysis_performed is True
    assert result.validation.status == ValidationStatus.VALID
    assert result.summary.endpoint_count == 11
    assert result.summary.dependency_count == len(result.dependencies)
    assert result.contract_name and result.contract_version
    assert result.graph_analysis is not None
    assert result.graph_analysis.node_count == 11


def test_invalid_spec_is_not_analysed_by_default(invalid_yaml_bytes: bytes, settings: Settings) -> None:
    spec = yaml.safe_load(invalid_yaml_bytes)
    result = analyse_spec(spec, settings)
    assert result.meta.analysis_performed is False
    assert result.validation.status == ValidationStatus.INVALID
    assert result.endpoints == []


def test_continue_on_error_still_analyses_non_blocking_errors(invalid_yaml_bytes: bytes, settings: Settings) -> None:
    spec = yaml.safe_load(invalid_yaml_bytes)
    result = analyse_spec(spec, settings, continue_on_error=True)
    assert result.meta.analysis_performed is True
    assert result.summary.endpoint_count == 2  # 'fetch' on /broken is skipped, not crashed on


def test_blocking_errors_never_proceed_even_with_continue_on_error(settings: Settings) -> None:
    result = analyse_spec({"openapi": "3.0.3", "info": {"title": "x", "version": "1"}}, settings, continue_on_error=True)
    assert result.meta.analysis_performed is False


def test_result_is_fully_json_serialisable(ecommerce_spec: dict, settings: Settings) -> None:
    result = analyse_spec(ecommerce_spec, settings)
    text = json.dumps(result_to_dict(result))
    assert '"contract_name"' in text


def test_graphml_export_matches_dependency_count(ecommerce_spec: dict, settings: Settings) -> None:
    result = analyse_spec(ecommerce_spec, settings)
    xml_text = result_graphml(result)
    assert xml_text.count("<edge ") == len(result.dependencies)


def test_write_outputs_creates_files_and_blocks_traversal(ecommerce_spec: dict, settings: Settings, tmp_path) -> None:  # type: ignore[no-untyped-def]
    result = analyse_spec(ecommerce_spec, settings)
    written = write_outputs(result, tmp_path, stem="../../evil")
    assert written["json"].parent == tmp_path.resolve()
    assert written["json"].exists()
    data = json.loads(written["json"].read_text())
    assert data["summary"]["api_title"] == "Sample E-Commerce API"


def test_min_dependency_confidence_override(ecommerce_spec: dict, settings: Settings) -> None:
    permissive = analyse_spec(ecommerce_spec, settings, min_dependency_confidence=0.0)
    strict = analyse_spec(ecommerce_spec, settings, min_dependency_confidence=0.99)
    assert len(permissive.dependencies) >= len(strict.dependencies)
