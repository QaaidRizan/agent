"""ERP execution and input validation tests."""

import logging
from types import SimpleNamespace

import pytest

from app.modules.tools import http_executor
from app.modules.tools.http_executor import trim_response, validate_tool_config
from app.modules.tools.schemas import CreateTool, UpdateTool


@pytest.mark.asyncio
async def test_http_executor_rejects_private_dns_before_decrypt(monkeypatch):
    async def private_host(host):
        raise ValueError("Private host")

    monkeypatch.setattr(http_executor, "_public_host", private_host)
    monkeypatch.setattr(
        http_executor,
        "decrypt_secret",
        lambda *args: pytest.fail("secret decrypted before DNS check"),
    )
    connection = SimpleNamespace(
        base_url="https://private.example", encrypted_secret="ciphertext", secret_key_version=1
    )
    result = await http_executor.fetch_erp(connection, "/api/health", [])
    assert result["ok"] is False
    assert result["error"]["code"] == "erp_unreachable"


@pytest.mark.asyncio
async def test_erp_timing_log_has_safe_phase_durations(monkeypatch, caplog):
    import httpx

    original_client = httpx.AsyncClient
    monkeypatch.setattr(
        http_executor.httpx,
        "AsyncClient",
        lambda **kwargs: original_client(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json={"id": "order-1"})
            ),
            **kwargs,
        ),
    )
    monkeypatch.setattr(
        http_executor,
        "get_settings",
        lambda: SimpleNamespace(allow_insecure_local_connections=True),
    )
    monkeypatch.setattr(http_executor, "decrypt_secret", lambda *args: "private-secret")
    connection = SimpleNamespace(
        base_url="http://localhost:8000",
        encrypted_secret="ciphertext",
        secret_key_version=1,
        auth_type="bearer",
        enabled=True,
    )

    with caplog.at_level(logging.INFO, logger=http_executor.__name__):
        result = await http_executor.fetch_erp(connection, "/orders/123", ["id"])

    assert result["ok"] is True
    timing = next(
        record.getMessage() for record in caplog.records if "erp_tool_timing" in record.message
    )
    assert all(field in timing for field in ("dns_ms=", "http_ms=", "parse_ms=", "total_ms="))
    assert "private-secret" not in timing
    assert "ciphertext" not in timing
    assert "/orders/123" not in timing


def test_url_argument_cannot_change_path():
    with pytest.raises(ValueError):
        http_executor.build_path("/invoice/{invoiceId}", {"invoiceId": "../admin"})
    assert (
        http_executor.build_path("/invoice/{invoiceId}", {"invoiceId": "INV 1042"})
        == "/invoice/INV%201042"
    )


def test_method_is_optional_nullable_and_defaults_to_get():
    values = {
        "name": "update_order",
        "description": "Update one order using its ID and fields.",
        "connection_id": "c761aebf-94b8-4a48-aa43-bb08d93a8729",
        "url_template": "/orders/{orderId}",
        "input_schema": {
            "type": "object",
            "properties": {"orderId": {"type": "string"}},
            "required": ["orderId"],
        },
    }
    assert CreateTool(**values).method == "GET"
    assert CreateTool(**values, method=None).method is None
    assert CreateTool(**values, method="DELETE").method == "DELETE"
    assert UpdateTool(method=None).model_dump(exclude_unset=True) == {"method": None}


def test_response_fields_allowlist_and_rename_nested_array():
    raw = {
        "id": "INV-1",
        "grand_total": 57,
        "secret": "hidden",
        "lines": [{"name": "Widget", "qty": 2, "secret": "hidden"}],
    }
    fields = ["id", "grand_total=total", "lines[].name=productName", "lines[].qty=quantity"]
    assert trim_response(raw, fields) == {
        "id": "INV-1",
        "total": 57,
        "lines": [{"productName": "Widget", "quantity": 2}],
    }


def test_tool_rejects_unrequired_placeholder_and_remote_ref():
    schema = {"type": "object", "properties": {"id": {"type": "string"}}, "required": []}
    with pytest.raises(ValueError):
        validate_tool_config(schema, "/invoices/{id}", [])
    schema["$ref"] = "https://example.com/schema.json"
    with pytest.raises(ValueError):
        validate_tool_config(schema, "/invoices", [])


def test_tool_config_accepts_line_item_objects_in_write_arrays():
    schema = {
        "type": "object",
        "properties": {
            "purchase_order_id": {"type": "string"},
            "lines": {
                "type": "array",
                "items": {
                    "type": "object",
                    "required": ["product_id", "quantity", "unit"],
                    "properties": {
                        "product_id": {"type": "string"},
                        "quantity": {"type": "number", "minimum": 0.000001},
                        "unit": {"type": "string"},
                    },
                },
            },
        },
        "required": ["purchase_order_id", "lines"],
    }
    validate_tool_config(schema, "/api/purchase-orders/{purchase_order_id}", [])

    schema["properties"]["lines"]["items"]["properties"]["terms"] = {
        "type": "object",
        "properties": {
            "nested": {
                "type": "object",
                "properties": {"id": {"type": "string"}},
            }
        },
    }
    with pytest.raises(ValueError, match="Nested objects are supported only"):
        validate_tool_config(schema, "/api/purchase-orders/{purchase_order_id}", [])


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["PUT", "DELETE"])
async def test_write_tool_sends_only_non_path_arguments_as_json(monkeypatch, method):
    import httpx

    captured = {}

    def respond(request):
        captured["method"] = request.method
        captured["url"] = str(request.url)
        captured["body"] = request.read()
        return httpx.Response(204)

    original_client = httpx.AsyncClient
    monkeypatch.setattr(
        http_executor.httpx,
        "AsyncClient",
        lambda **kwargs: original_client(transport=httpx.MockTransport(respond), **kwargs),
    )
    monkeypatch.setattr(
        http_executor,
        "get_settings",
        lambda: SimpleNamespace(allow_insecure_local_connections=True),
    )
    monkeypatch.setattr(http_executor, "decrypt_secret", lambda *args: "private-secret")
    connection = SimpleNamespace(
        base_url="http://localhost:8000",
        encrypted_secret="ciphertext",
        secret_key_version=1,
        auth_type="bearer",
        enabled=True,
    )
    tool = SimpleNamespace(
        input_schema={
            "type": "object",
            "properties": {
                "orderId": {"type": "string"},
                "lines": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "product_id": {"type": "string"},
                            "quantity": {"type": "number"},
                            "unit": {"type": "string"},
                        },
                        "required": ["product_id", "quantity", "unit"],
                    },
                },
            },
            "required": ["orderId", "lines"],
        },
        scope="client",
        connection_id="connection-id",
        url_template="/orders/{orderId}",
        method=method,
        response_fields=[],
    )

    result = await http_executor.execute_tool(
        tool,
        {
            "orderId": "ORD-42",
            "status": "approved",
            "note": "Checked by user",
            "lines": [{"product_id": "p-1", "quantity": 2, "unit": "BOX"}],
        },
        connection,
    )

    assert result is None
    assert captured == {
        "method": method,
        "url": "http://localhost:8000/orders/ORD-42",
        "body": (
            b'{"status":"approved","note":"Checked by user",'
            b'"lines":[{"product_id":"p-1","quantity":2,"unit":"BOX"}]}'
        ),
    }
