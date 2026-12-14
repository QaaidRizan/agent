from uuid import uuid4

from fastapi.testclient import TestClient

from app.api.dependencies import get_ctx
from app.core.config import get_settings
from app.core.security import Ctx
from app.main import app


def test_openapi_exposes_expected_operations():
    paths = app.openapi()["paths"]
    expected = {
        "/health": {"get"},
        "/api/v1/me": {"get"},
        "/api/v1/clients": {"get", "post"},
        "/api/v1/clients/{client_id}/members": {"post"},
        "/api/v1/connections": {"get", "post"},
        "/api/v1/connections/{connection_id}": {"get", "patch", "delete"},
        "/api/v1/connections/{connection_id}/test": {"post"},
        "/api/v1/tools": {"get", "post"},
        "/api/v1/tools/{tool_id}": {"get", "put", "delete"},
        "/api/v1/tools/{tool_id}/test": {"post"},
        "/api/v1/agents": {"get", "post"},
        "/api/v1/agents/{agent_id}": {"get", "patch", "delete"},
        "/api/v1/agents/{agent_id}/runs": {"get", "post"},
        "/api/v1/agents/{agent_id}/run-preflight": {"get"},
        "/api/v1/agents/{agent_id}/model-selection": {"get", "put"},
        "/api/v1/model-catalog": {"get"},
        "/api/v1/model-providers": {"get"},
        "/api/v1/runs": {"get"},
        "/api/v1/runs/{run_id}": {"get"},
        "/api/v1/runs/{run_id}/audit": {"get"},
        "/api/v1/audit-events": {"get"},
        "/api/v1/audit-events/{event_id}": {"get"},
    }
    if get_settings().agent_chat_enabled:
        chats = "/api/v1/agents/{agent_id}/chats"
        expected.update(
            {
                chats: {"get", "post"},
                chats + "/{chat_id}": {"get"},
                chats + "/{chat_id}/messages": {"post"},
                chats + "/{chat_id}/archive": {"post"},
            }
        )
    if get_settings().auth_enabled:
        expected.update(
            {
                f"/api/v1/auth/{action}": {"post"}
                for action in ("signup", "signin", "refresh", "signout")
            }
        )
    assert {path: set(operations) for path, operations in paths.items()} == expected


def test_tenant_route_requires_context():
    response = TestClient(app).get("/api/v1/connections")
    assert response.status_code == (401 if get_settings().auth_enabled else 400)


def test_invalid_input_uses_api_error_shape():
    client_id = uuid4()
    app.dependency_overrides[get_ctx] = lambda: Ctx(uuid4(), client_id, "viewer", False, ())
    try:
        response = TestClient(app).get("/api/v1/runs/not-a-uuid")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "validation_error"
