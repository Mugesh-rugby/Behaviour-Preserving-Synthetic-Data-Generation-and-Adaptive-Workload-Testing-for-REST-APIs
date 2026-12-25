"""Session state: tokens, ids, and other values extracted from live responses (Feature 6).

The extraction syntax (``"id"``, ``"items[].id"``) matches Module 1's own
``IdentifierBinding.produced_field`` exactly, so a binding Module 1 already
computed can be used as an extraction rule verbatim - no re-deriving, no
second JSONPath dialect to keep in sync.
"""
from __future__ import annotations

import re
from typing import Any

_PATH_TOKEN_RE = re.compile(r"([^.\[\]]+)(\[\])?")


class ExtractionError(Exception):
    """Raised when a value cannot be extracted; callers record this, they don't crash."""


def extract_path(data: Any, path: str, array_index: int = 0) -> Any:
    """Resolve a dotted/bracket path like ``"id"`` or ``"items[].id"`` against
    parsed JSON. ``[]`` means "take the selected element of this array";
    anything the rule can't resolve raises :class:`ExtractionError` with a
    precise reason, it never returns a made-up value.
    """
    current = data
    for match in _PATH_TOKEN_RE.finditer(path):
        key, is_array = match.group(1), bool(match.group(2))
        if not isinstance(current, dict) or key not in current:
            raise ExtractionError(f"Path '{path}': key '{key}' not found in {type(current).__name__} response.")
        current = current[key]
        if is_array:
            if not isinstance(current, list) or not current:
                raise ExtractionError(f"Path '{path}': expected a non-empty array at '{key}'.")
            if not 0 <= array_index < len(current):
                raise ExtractionError(
                    f"Path '{path}': array index {array_index} is outside the {len(current)} values at '{key}'."
                )
            current = current[array_index]
    return current


class StateManager:
    """A per-workflow-run key/value store for extracted identifiers and credentials."""

    def __init__(self) -> None:
        self._values: dict[str, Any] = {}
        self._provenance: dict[str, str] = {}
        self.extraction_failures: list[str] = []

    def set(self, key: str, value: Any, provenance: str | None = None) -> None:
        self._values[key] = value
        if provenance is None:
            self._provenance.pop(key, None)
        else:
            self._provenance[key] = provenance

    def get(self, key: str, default: Any = None) -> Any:
        return self._values.get(key, default)

    def has(self, key: str) -> bool:
        return key in self._values

    def provenance(self, key: str) -> str | None:
        return self._provenance.get(key)

    def extract_from_response(
        self,
        response_json: Any,
        state_key: str,
        source_path: str,
        array_index: int = 0,
    ) -> bool:
        """Extract ``source_path`` from ``response_json`` and store it under ``state_key``.

        Returns whether extraction succeeded; a failure is recorded (not raised)
        so the caller can decide whether that particular extraction was required.
        """
        try:
            value = extract_path(response_json, source_path, array_index=array_index)
        except ExtractionError as exc:
            self.extraction_failures.append(f"{state_key}: {exc}")
            return False
        self.set(state_key, value, provenance="target_api")
        return True

    def snapshot(self) -> dict[str, Any]:
        return dict(self._values)
