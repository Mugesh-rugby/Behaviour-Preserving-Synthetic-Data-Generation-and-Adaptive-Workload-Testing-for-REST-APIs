from __future__ import annotations

import pytest

from app.module3_behaviour_engine.state_manager import ExtractionError, StateManager, extract_path


def test_simple_key_extraction():
    assert extract_path({"id": 42}, "id") == 42


def test_array_first_element_extraction():
    assert extract_path({"items": [{"id": 7}, {"id": 8}]}, "items[].id") == 7
    assert extract_path({"items": [{"id": 7}, {"id": 8}]}, "items[].id", array_index=1) == 8


def test_missing_key_raises_extraction_error():
    with pytest.raises(ExtractionError):
        extract_path({"id": 1}, "token")


def test_missing_array_or_empty_array_raises():
    with pytest.raises(ExtractionError):
        extract_path({"items": []}, "items[].id")
    with pytest.raises(ExtractionError):
        extract_path({"items": "not a list"}, "items[].id")


def test_state_manager_records_failure_instead_of_raising():
    state = StateManager()
    ok = state.extract_from_response({"id": 1}, "order_id", "missing_field")
    assert not ok
    assert state.extraction_failures
    assert not state.has("order_id")


def test_state_manager_stores_and_returns_extracted_value():
    state = StateManager()
    ok = state.extract_from_response({"id": 99}, "user_id", "id")
    assert ok
    assert state.get("user_id") == 99
    assert state.has("user_id")


def test_state_manager_get_default_for_absent_key():
    state = StateManager()
    assert state.get("nope", default="fallback") == "fallback"
