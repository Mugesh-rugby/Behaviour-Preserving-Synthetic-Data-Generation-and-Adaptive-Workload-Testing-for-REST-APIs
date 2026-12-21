"""Tests for app.module1_spec_analyser.loader.

Covers scenarios 1-6 of the master prompt's testing requirements:
valid JSON/YAML, invalid JSON/YAML, size limits, URL validation (SSRF),
path-jail enforcement, and friendly error messages.
"""
from __future__ import annotations

import httpx
import pytest

from app.core.config import Settings
from app.module1_spec_analyser.loader import (
    SpecLoadError,
    load_from_bytes,
    load_from_path,
    load_from_url,
    validate_url,
)


# ---------------------------------------------------------------------------
# Valid input (scenarios 1-2)
# ---------------------------------------------------------------------------
def test_loads_valid_yaml(ecommerce_yaml_bytes: bytes, settings: Settings) -> None:
    loaded = load_from_bytes(ecommerce_yaml_bytes, "ecommerce_api.yaml", settings)
    assert loaded.format == "yaml"
    assert loaded.spec["info"]["title"] == "Sample E-Commerce API"


def test_loads_valid_json(ecommerce_json_bytes: bytes, settings: Settings) -> None:
    loaded = load_from_bytes(ecommerce_json_bytes, "ecommerce_api.json", settings)
    assert loaded.format == "json"
    assert loaded.spec["info"]["title"] == "Sample E-Commerce API"


def test_yaml_and_json_twins_are_equivalent(ecommerce_yaml_bytes: bytes, ecommerce_json_bytes: bytes, settings: Settings) -> None:
    from_yaml = load_from_bytes(ecommerce_yaml_bytes, "a.yaml", settings).spec
    from_json = load_from_bytes(ecommerce_json_bytes, "a.json", settings).spec
    assert from_yaml == from_json


def test_yaml_dates_stay_strings(settings: Settings) -> None:
    """Regression: PyYAML's default resolver turns bare dates into datetime.date."""
    raw = b"openapi: 3.0.3\ninfo:\n  title: x\n  version: '1.0'\nx-release-date: 2026-01-01\npaths: {}\n"
    loaded = load_from_bytes(raw, "a.yaml", settings)
    assert loaded.spec["x-release-date"] == "2026-01-01"


# ---------------------------------------------------------------------------
# Invalid input (scenarios 3-4)
# ---------------------------------------------------------------------------
def test_invalid_json_reports_location(settings: Settings) -> None:
    with pytest.raises(SpecLoadError) as excinfo:
        load_from_bytes(b'{"openapi": "3.0.3",}', "a.json", settings)
    assert excinfo.value.code == "INVALID_JSON"
    assert "line" in excinfo.value.message


def test_invalid_yaml_reports_location(settings: Settings) -> None:
    with pytest.raises(SpecLoadError) as excinfo:
        load_from_bytes(b"openapi: 3.0.3\n  bad indent: [1, 2\n", "a.yaml", settings)
    assert excinfo.value.code == "INVALID_YAML"


def test_empty_file_is_rejected(settings: Settings) -> None:
    with pytest.raises(SpecLoadError) as excinfo:
        load_from_bytes(b"", "a.yaml", settings)
    assert excinfo.value.code == "EMPTY_FILE"


def test_non_object_root_is_rejected(settings: Settings) -> None:
    with pytest.raises(SpecLoadError) as excinfo:
        load_from_bytes(b"- just\n- a\n- list\n", "a.yaml", settings)
    assert excinfo.value.code == "NOT_AN_OBJECT"


def test_unsupported_extension_is_rejected(settings: Settings) -> None:
    with pytest.raises(SpecLoadError) as excinfo:
        load_from_bytes(b"{}", "a.txt", settings)
    assert excinfo.value.code == "UNSUPPORTED_EXTENSION"


def test_file_too_large_is_rejected(settings: Settings) -> None:
    tiny = Settings(max_spec_size_bytes=10)
    with pytest.raises(SpecLoadError) as excinfo:
        load_from_bytes(b'{"openapi": "3.0.3"}', "a.json", tiny)
    assert excinfo.value.code == "FILE_TOO_LARGE"


def test_yaml_alias_bomb_is_rejected(settings: Settings) -> None:
    """Billion-laughs style expansion must not exhaust memory."""
    lines = ["openapi: 3.0.3", "a0: &a0 ['x','x','x','x','x','x','x','x','x','x']"]
    for i in range(1, 12):
        lines.append(f"a{i}: &a{i} [*a{i-1},*a{i-1},*a{i-1},*a{i-1},*a{i-1},*a{i-1},*a{i-1},*a{i-1},*a{i-1},*a{i-1}]")
    lines.append(f"bomb: *a11")
    tight = Settings(max_spec_nodes=1000)
    with pytest.raises(SpecLoadError) as excinfo:
        load_from_bytes("\n".join(lines).encode(), "a.yaml", tight)
    assert excinfo.value.code == "SPEC_TOO_COMPLEX"


# ---------------------------------------------------------------------------
# Local file access / path jail
# ---------------------------------------------------------------------------
def test_load_from_allowed_path(settings: Settings) -> None:
    loaded = load_from_path("ecommerce_api.yaml", settings, allowed_dirs=settings.allowed_spec_dirs)
    assert loaded.source_type == "path"


def test_load_from_path_outside_allowed_dirs_is_rejected(settings: Settings, tmp_path) -> None:  # type: ignore[no-untyped-def]
    outside = tmp_path / "outside.yaml"
    outside.write_text("openapi: 3.0.3\n")
    with pytest.raises(SpecLoadError) as excinfo:
        load_from_path(outside, settings, allowed_dirs=settings.allowed_spec_dirs)
    assert excinfo.value.code == "PATH_NOT_ALLOWED"


def test_load_from_path_traversal_is_rejected(settings: Settings) -> None:
    with pytest.raises(SpecLoadError) as excinfo:
        load_from_path("../../../../etc/passwd", settings, allowed_dirs=settings.allowed_spec_dirs)
    assert excinfo.value.code in {"PATH_NOT_ALLOWED", "UNSUPPORTED_EXTENSION"}


def test_load_from_missing_path(settings: Settings) -> None:
    with pytest.raises(SpecLoadError) as excinfo:
        load_from_path("does_not_exist.yaml", settings, allowed_dirs=settings.allowed_spec_dirs)
    assert excinfo.value.code == "FILE_NOT_FOUND"


# ---------------------------------------------------------------------------
# URL fetching (scenario 6: inaccessible URLs / network errors / SSRF)
# ---------------------------------------------------------------------------
def test_validate_url_rejects_non_http_scheme(settings: Settings) -> None:
    with pytest.raises(SpecLoadError) as excinfo:
        validate_url("ftp://example.com/spec.yaml", settings)
    assert excinfo.value.code == "INVALID_URL"


def test_validate_url_rejects_credentials(settings: Settings) -> None:
    with pytest.raises(SpecLoadError) as excinfo:
        validate_url("https://user:pass@example.com/spec.yaml", settings)
    assert excinfo.value.code == "INVALID_URL"


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.5", "169.254.169.254", "192.168.1.1", "::1"])
def test_validate_url_blocks_private_addresses(settings: Settings, ip: str) -> None:
    with pytest.raises(SpecLoadError) as excinfo:
        validate_url("http://internal.example.com/spec.yaml", settings, resolver=lambda host: [ip])
    assert excinfo.value.code == "URL_NOT_ALLOWED"


def test_validate_url_allows_public_address(settings: Settings) -> None:
    normalised = validate_url("https://example.com/spec.yaml", settings, resolver=lambda host: ["93.184.216.34"])
    assert normalised == "https://example.com/spec.yaml"


def test_validate_url_respects_host_allowlist(settings: Settings) -> None:
    restricted = Settings(url_allowed_hosts=("good.example.com",))
    with pytest.raises(SpecLoadError) as excinfo:
        validate_url("https://evil.example.com/spec.yaml", restricted, resolver=lambda host: ["93.184.216.34"])
    assert excinfo.value.code == "URL_HOST_NOT_ALLOWED"


def test_url_fetch_can_be_disabled() -> None:
    disabled = Settings(allow_url_fetch=False)
    with pytest.raises(SpecLoadError) as excinfo:
        validate_url("https://example.com/spec.yaml", disabled)
    assert excinfo.value.code == "URL_FETCH_DISABLED"


def test_load_from_url_success(ecommerce_yaml_bytes: bytes, settings: Settings) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=ecommerce_yaml_bytes, headers={"content-type": "application/yaml"})

    transport = httpx.MockTransport(handler)
    loaded = load_from_url(
        "https://example.com/spec.yaml", settings, transport=transport, resolver=lambda h: ["93.184.216.34"]
    )
    assert loaded.spec["info"]["title"] == "Sample E-Commerce API"
    assert loaded.source_type == "url"


def test_load_from_url_http_error(settings: Settings) -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(404))
    with pytest.raises(SpecLoadError) as excinfo:
        load_from_url("https://example.com/missing.yaml", settings, transport=transport, resolver=lambda h: ["93.184.216.34"])
    assert excinfo.value.code == "URL_HTTP_ERROR"


def test_load_from_url_network_error(settings: Settings) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom")

    transport = httpx.MockTransport(handler)
    with pytest.raises(SpecLoadError) as excinfo:
        load_from_url("https://example.com/spec.yaml", settings, transport=transport, resolver=lambda h: ["93.184.216.34"])
    assert excinfo.value.code == "URL_FETCH_FAILED"


def test_load_from_url_follows_redirect_and_revalidates(ecommerce_yaml_bytes: bytes, settings: Settings) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if str(request.url).endswith("/first.yaml"):
            return httpx.Response(302, headers={"location": "https://example.com/second.yaml"})
        return httpx.Response(200, content=ecommerce_yaml_bytes)

    transport = httpx.MockTransport(handler)
    loaded = load_from_url(
        "https://example.com/first.yaml", settings, transport=transport, resolver=lambda h: ["93.184.216.34"]
    )
    assert calls["n"] == 2
    assert loaded.spec["info"]["title"] == "Sample E-Commerce API"


def test_load_from_url_too_large(ecommerce_yaml_bytes: bytes) -> None:
    tiny = Settings(max_spec_size_bytes=100)
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=ecommerce_yaml_bytes))
    with pytest.raises(SpecLoadError) as excinfo:
        load_from_url("https://example.com/spec.yaml", tiny, transport=transport, resolver=lambda h: ["93.184.216.34"])
    assert excinfo.value.code == "FILE_TOO_LARGE"
