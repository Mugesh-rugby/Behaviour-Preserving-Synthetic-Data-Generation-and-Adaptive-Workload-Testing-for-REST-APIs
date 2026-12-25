from __future__ import annotations

import httpx
import pytest

from app.module3_behaviour_engine.api_client import ApiClient
from app.module3_behaviour_engine.request_builder import PreparedRequest


def test_successful_request_against_mock_app_records_status_and_body(mock_api_client):
    prepared = PreparedRequest(method="GET", url="/health")
    result, body = mock_api_client.send("GET /health", prepared)
    assert result.success
    assert result.status_code == 200
    assert body == {"status": "ok"}
    assert result.response_time_ms >= 0


def test_http_error_status_is_recorded_as_a_failure(mock_api_client):
    prepared = PreparedRequest(method="GET", url="/products/999999")
    result, _ = mock_api_client.send("GET /products/{product_id}", prepared)
    assert result.status_code == 404
    assert not result.success
    assert result.error_type == "http_error"


def test_prepared_request_with_an_error_type_is_never_sent(mock_api_client):
    prepared = PreparedRequest(method="GET", url="/health", error_type="missing_credential", error_detail="no token")
    result, body = mock_api_client.send("GET /health", prepared)
    assert not result.success
    assert result.status_code is None
    assert result.error_type == "missing_credential"
    assert body is None


def test_timeout_is_recorded_not_raised():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("simulated timeout", request=request)

    transport = httpx.MockTransport(handler)
    with ApiClient(base_url="http://test", transport=transport) as client:
        prepared = PreparedRequest(method="GET", url="/health")
        result, body = client.send("GET /health", prepared)
    assert not result.success
    assert result.error_type == "timeout"
    assert body is None


def test_connection_error_is_recorded_not_raised():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("simulated connection failure", request=request)

    transport = httpx.MockTransport(handler)
    with ApiClient(base_url="http://test", transport=transport) as client:
        prepared = PreparedRequest(method="GET", url="/health")
        result, body = client.send("GET /health", prepared)
    assert not result.success
    assert result.error_type == "connection_error"


def test_invalid_json_response_is_recorded_not_raised():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code=200, content=b"not json at all")

    transport = httpx.MockTransport(handler)
    with ApiClient(base_url="http://test", transport=transport) as client:
        prepared = PreparedRequest(method="GET", url="/whatever")
        result, body = client.send("GET /whatever", prepared)
    assert result.status_code == 200
    assert result.error_type == "invalid_json"
    assert body is None
