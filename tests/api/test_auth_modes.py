"""Temporary no-login mode and restoration of bearer authentication."""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.sql.functions import count

from app import main
from app.api import dependencies
from app.core import security
from app.core.config import get_settings
from app.db.session import get_db


@pytest.fixture
def api_factory(monkeypatch):
    settings = get_settings()
    client_id = uuid4()
    statements = []

    def build(*, auth_enabled=False, client_exists=True):
        configured = settings.model_copy(update={"auth_enabled": auth_enabled})
        monkeypatch.setattr(main, "get_settings", lambda: configured)
        monkeypatch.setattr(dependencies, "get_settings", lambda: configured)

        class Session:
            async def scalar(self, statement):
                statements.append(statement)
                if isinstance(statement.selected_columns[0], count):
                    return 0
                if client_exists:
                    return SimpleNamespace(id=client_id, name="Test tenant")
                return None

            async def scalars(self, statement):
                statements.append(statement)
                return SimpleNamespace(all=lambda: [])

            async def execute(self, statement):
                return SimpleNamespace(all=lambda: [(client_id, "viewer", "Test tenant")])

        app = main.create_app()
        app.dependency_overrides[get_db] = lambda: Session()
        return TestClient(app)

    return build, client_id, statements


def test_no_login_mode_returns_tenant_scoped_data_without_token(api_factory):
    build, client_id, statements = api_factory
    client = build()
    response = client.get("/api/v1/connections", headers={"X-Client-Id": str(client_id)})
    assert response.status_code == 200
    assert response.json() == {"data": [], "next_cursor": None, "total": 0}
    assert len(statements) == 3
    assert all(client_id in query.compile().params.values() for query in statements)
    assert "clients.enabled IS true" in str(statements[0])


def test_no_login_mode_can_list_clients_before_selecting_tenant(api_factory):
    build, _, _ = api_factory
    assert build().get("/api/v1/clients").status_code == 200


def test_no_login_mode_requires_explicit_tenant_for_tenant_data(api_factory):
    build, _, _ = api_factory
    response = build().get("/api/v1/connections")
    assert response.status_code == 400
    assert response.json()["error"]["message"] == "X-Client-Id required"


def test_no_login_mode_rejects_unknown_or_disabled_client(api_factory):
    build, client_id, _ = api_factory
    response = build(client_exists=False).get(
        "/api/v1/connections", headers={"X-Client-Id": str(client_id)}
    )
    assert response.status_code == 404


def test_no_login_mode_keeps_internal_prompt_edits_locked(api_factory):
    build, client_id, _ = api_factory
    response = build().post(
        "/api/v1/agents",
        headers={"X-Client-Id": str(client_id)},
        json={"name": "Test", "model": "gemini-3.5-flash-lite", "internal_prompt": "Override"},
    )
    assert response.status_code == 403


def test_no_login_identity_uses_stable_development_actor(api_factory):
    build, client_id, _ = api_factory
    client = build()
    response = client.get("/api/v1/me", headers={"X-Client-Id": str(client_id)})
    assert response.status_code == 200
    data = response.json()
    assert data["user_id"] == str(get_settings().development_user_id)
    assert data["client"]["id"] == str(client_id)
    assert data["platform_admin"] is False


@pytest.mark.parametrize("auth_enabled", [False, True])
def test_auth_routes_and_openapi_follow_mode(api_factory, auth_enabled):
    build, _, _ = api_factory
    client = build(auth_enabled=auth_enabled)
    document = client.get("/openapi.json").json()
    assert ("/api/v1/auth/signin" in document["paths"]) == auth_enabled
    security_scheme = document["paths"]["/api/v1/connections"]["get"].get("security")
    assert bool(security_scheme) == auth_enabled
    if not auth_enabled:
        assert client.post("/api/v1/auth/signin", json={}).status_code == 404


def test_reenabled_auth_requires_token(api_factory):
    build, _, _ = api_factory
    response = build(auth_enabled=True).get("/api/v1/connections")
    assert response.status_code == 401


def test_reenabled_auth_uses_verified_memberships(api_factory, monkeypatch):
    build, client_id, _ = api_factory
    monkeypatch.setattr(security, "verify_token", lambda token: {"sub": str(uuid4())})
    client = build(auth_enabled=True)
    assert (
        client.get(
            "/api/v1/connections",
            headers={"Authorization": "Bearer test", "X-Client-Id": str(client_id)},
        ).status_code
        == 200
    )
    assert (
        client.get(
            "/api/v1/connections",
            headers={"Authorization": "Bearer test", "X-Client-Id": str(uuid4())},
        ).status_code
        == 403
    )
