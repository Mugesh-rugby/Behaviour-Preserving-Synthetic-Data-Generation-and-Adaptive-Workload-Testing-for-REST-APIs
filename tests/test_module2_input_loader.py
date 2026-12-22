"""Tests for app.module2_synthetic_data.input_loader."""
from __future__ import annotations

import json

import pytest

from app.module2_synthetic_data.input_loader import InputLoadError, load_module1_result


def test_loads_real_module1_output(module1_result) -> None:  # type: ignore[no-untyped-def]
    assert module1_result.summary.api_title == "Sample E-Commerce API"
    assert module1_result.meta.analysis_performed is True


def test_loads_from_dict(module1_result) -> None:  # type: ignore[no-untyped-def]
    from app.module1_spec_analyser.exporter import result_to_dict

    raw = result_to_dict(module1_result)
    loaded = load_module1_result(raw)
    assert loaded.summary.api_title == module1_result.summary.api_title


def test_loads_from_json_file(module1_result, tmp_path) -> None:  # type: ignore[no-untyped-def]
    from app.module1_spec_analyser.exporter import result_to_json

    path = tmp_path / "module1_output.json"
    path.write_text(result_to_json(module1_result))
    loaded = load_module1_result(path)
    assert loaded.summary.endpoint_count == module1_result.summary.endpoint_count


def test_missing_file_raises_clear_error() -> None:
    with pytest.raises(InputLoadError) as excinfo:
        load_module1_result("does_not_exist.json")
    assert excinfo.value.code == "FILE_NOT_FOUND"


def test_invalid_json_raises_clear_error(tmp_path) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "bad.json"
    path.write_text("{not valid json")
    with pytest.raises(InputLoadError) as excinfo:
        load_module1_result(path)
    assert excinfo.value.code == "INVALID_JSON"


def test_wrong_shape_raises_clear_error(tmp_path) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "wrong.json"
    path.write_text(json.dumps({"hello": "world"}))
    with pytest.raises(InputLoadError) as excinfo:
        load_module1_result(path)
    assert excinfo.value.code == "INVALID_MODULE1_OUTPUT"


def test_analysis_not_performed_is_rejected(module1_result) -> None:  # type: ignore[no-untyped-def]
    from app.module1_spec_analyser.exporter import result_to_dict

    raw = result_to_dict(module1_result)
    raw["meta"]["analysis_performed"] = False
    with pytest.raises(InputLoadError) as excinfo:
        load_module1_result(raw)
    assert excinfo.value.code == "ANALYSIS_NOT_PERFORMED"


def test_unsupported_contract_version_is_rejected(module1_result) -> None:  # type: ignore[no-untyped-def]
    from app.module1_spec_analyser.exporter import result_to_dict

    raw = result_to_dict(module1_result)
    raw["contract_version"] = "2.0.0"
    with pytest.raises(InputLoadError) as excinfo:
        load_module1_result(raw)
    assert excinfo.value.code == "UNSUPPORTED_CONTRACT_VERSION"


def test_no_schemas_is_rejected(module1_result) -> None:  # type: ignore[no-untyped-def]
    from app.module1_spec_analyser.exporter import result_to_dict

    raw = result_to_dict(module1_result)
    raw["schemas"] = []
    with pytest.raises(InputLoadError) as excinfo:
        load_module1_result(raw)
    assert excinfo.value.code == "NO_SCHEMAS"
