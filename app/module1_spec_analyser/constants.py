"""Shared constants and tiny helpers for the analyser."""
from __future__ import annotations

SUPPORTED_METHODS: tuple[str, ...] = ("get", "put", "post", "delete", "options", "head", "patch")
# Valid OpenAPI methods that this analyser deliberately does not process.
UNSUPPORTED_METHODS: tuple[str, ...] = ("trace", "query")
# Keys of a Path Item Object that are not operations.
PATH_ITEM_METADATA_KEYS = {"summary", "description", "servers", "parameters", "$ref"}

PARAMETER_LOCATIONS = {"query", "header", "path", "cookie"}

# Validation issue codes after which no meaningful analysis is possible,
# even when the caller asked to continue on errors.
BLOCKING_ERROR_CODES = {
    "ROOT_NOT_OBJECT",
    "MISSING_OPENAPI",
    "INVALID_OPENAPI_VERSION",
    "UNSUPPORTED_VERSION",
    "MISSING_PATHS",
    "INVALID_PATHS",
}


def classify_path_item_key(key: object) -> str:
    """Classify a key of a Path Item Object.

    Returns one of ``method``, ``unsupported_method``, ``metadata``,
    ``extension`` or ``unknown``.
    """
    if not isinstance(key, str):
        return "unknown"
    if key in SUPPORTED_METHODS:
        return "method"
    if key in UNSUPPORTED_METHODS:
        return "unsupported_method"
    if key in PATH_ITEM_METADATA_KEYS:
        return "metadata"
    if key.startswith("x-"):
        return "extension"
    return "unknown"


def escape_pointer_token(token: str) -> str:
    """Escape a key for use inside a JSON Pointer (RFC 6901)."""
    return str(token).replace("~", "~0").replace("/", "~1")


def make_local_ref(section: str, name: str) -> str:
    """Build ``#/components/<section>/<name>`` with correct escaping."""
    return f"#/components/{section}/{escape_pointer_token(name)}"
