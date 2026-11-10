"""Credential encryption, safe serialization, and URL validation."""

import base64
import os
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.integrations import crypto
from app.modules.connections import schemas as connection_schemas
from app.modules.connections.schemas import CreateConnection
from app.modules.connections.service import serialize
from app.modules.runs.service import serialize as serialize_run


def test_credentials_are_encrypted_and_never_serialized(monkeypatch):
    key = base64.b64encode(os.urandom(32)).decode()
    monkeypatch.setattr(
        crypto, "get_settings", lambda: SimpleNamespace(secret_encryption_key_v1=key)
    )
    encrypted = crypto.encrypt_secret("erp-password")
    assert "erp-password" not in encrypted
    assert crypto.decrypt_secret(encrypted) == "erp-password"
    row = SimpleNamespace(
        id="1",
        name="ERP",
        base_url="https://erp.example",
        auth_type="bearer",
        auth_header_name=None,
        auth_username=None,
        encrypted_secret=encrypted,
        enabled=True,
        created_at=None,
        updated_at=None,
    )
    output = serialize(row)
    assert output["has_secret"] is True
    assert "encrypted_secret" not in output
    assert "erp-password" not in str(output)


def test_private_prompt_snapshot_is_platform_admin_only():
    row = SimpleNamespace(
        id="r",
        agent_id="a",
        status="succeeded",
        input="check",
        context={},
        output="ok",
        error=None,
        model="claude-test",
        provider="anthropic",
        model_selection_id=None,
        total_input_tokens=1,
        total_output_tokens=1,
        started_at=None,
        finished_at=None,
        system_prompt_snapshot="private rules",
    )
    assert "system_prompt_snapshot" not in serialize_run(row, False)
    assert serialize_run(row, True)["system_prompt_snapshot"] == "private rules"


def test_connection_url_cannot_hide_credentials():
    with pytest.raises(ValidationError):
        CreateConnection(
            name="ERP",
            base_url="https://user:password@erp.example",
            auth_type="bearer",
            secret="token",
        )


def test_local_http_connection_requires_explicit_development_setting(monkeypatch):
    monkeypatch.setattr(
        connection_schemas,
        "get_settings",
        lambda: SimpleNamespace(allow_insecure_local_connections=False),
    )
    with pytest.raises(ValidationError):
        CreateConnection(
            name="Local ERP",
            base_url="http://127.0.0.1:8000",
            auth_type="bearer",
            secret="token",
        )

    monkeypatch.setattr(
        connection_schemas,
        "get_settings",
        lambda: SimpleNamespace(allow_insecure_local_connections=True),
    )
    connection = CreateConnection(
        name="Local ERP",
        base_url="http://127.0.0.1:8000",
        auth_type="bearer",
        secret="token",
    )
    assert str(connection.base_url).startswith("http://127.0.0.1")
