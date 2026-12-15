"""Exercise safe API responses across the router/service boundary."""

from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.api.dependencies import get_ctx
from app.core.model_catalog import DEFAULT_MODEL
from app.core.security import Ctx
from app.db.session import get_db
from app.main import create_app
from app.modules.agents import model_selection
from app.modules.agents.models import ModelSelection
from app.modules.runs.models import Run
from app.runtime import run_agent as runtime


@pytest.mark.parametrize("platform_admin", [False, True])
@pytest.mark.parametrize("resource", ["connections", "tools", "agents", "runs"])
def test_safe_resource_responses(resource, platform_admin):
    now = datetime.now(UTC)
    row = SimpleNamespace(
        id=uuid4(),
        name="ERP",
        description="Test ERP tool",
        enabled=True,
        created_at=now,
        updated_at=now,
        base_url="https://erp.example",
        auth_type="bearer",
        auth_header_name=None,
        auth_username=None,
        encrypted_secret="private-ciphertext",
        scope="client",
        type="read",
        connection_id=uuid4(),
        method="GET",
        url_template="/invoices",
        input_schema={"type": "object"},
        response_fields=[],
        model="test-model",
        provider="gemini",
        model_selection_id=None,
        internal_prompt="private prompt",
        external_prompt="client prompt",
        manual_run_trigger=None,
        max_steps=8,
        timeout_seconds=60,
        agent_id=uuid4(),
        status="succeeded",
        input="Check invoice",
        context={},
        output="Done",
        error=None,
        total_input_tokens=1,
        total_output_tokens=2,
        started_at=now,
        finished_at=now,
        system_prompt_snapshot="private snapshot",
    )

    class Session:
        async def scalar(self, statement):
            if statement.column_descriptions[0].get("entity") is ModelSelection:
                return None
            return row

        async def scalars(self, statement):
            return SimpleNamespace(all=lambda: [])

    app = create_app()
    app.dependency_overrides[get_ctx] = lambda: Ctx(uuid4(), uuid4(), "viewer", platform_admin, ())
    app.dependency_overrides[get_db] = lambda: Session()
    response = TestClient(app).get(f"/api/v1/{resource}/{row.id}")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["id"] == str(row.id)
    assert "private-ciphertext" not in response.text
    assert "encrypted_secret" not in data
    if resource == "connections":
        assert data["has_secret"] is True
    if resource == "agents":
        assert ("internal_prompt" in data) == platform_admin
        assert data["manual_run_trigger"] is None
    if resource == "runs":
        assert ("system_prompt_snapshot" in data) == platform_admin
        assert data["steps"] == []
        assert data["usage"] == {"input_tokens": 1, "output_tokens": 2}


def test_start_run_connects_authorization_runtime_and_response(monkeypatch):
    client_id, agent_id, user_id = uuid4(), uuid4(), uuid4()
    agent = SimpleNamespace(
        id=agent_id,
        enabled=True,
        model="test-model",
        internal_prompt="private",
        external_prompt="",
        max_steps=8,
        timeout_seconds=5,
    )

    class Session:
        def __init__(self):
            self.rows = []
            self.reads = 0

        async def scalar(self, statement):
            if statement.column_descriptions[0].get("entity") is ModelSelection:
                return SimpleNamespace(id=uuid4(), provider="gemini", model=DEFAULT_MODEL)
            self.reads += 1
            return agent if self.reads == 1 else 0

        async def scalars(self, statement):
            return SimpleNamespace(all=lambda: [])

        def add(self, row):
            self.rows.append(row)

        async def commit(self):
            pass

        async def refresh(self, row):
            if isinstance(row, Run) and row.id is None:
                row.id = uuid4()
                row.total_input_tokens = row.total_output_tokens = 0
                row.started_at = datetime.now(UTC)

    async def generate(*args, **kwargs):
        return {"content": [{"type": "text", "text": "Checked"}], "stop_reason": "end_turn"}

    monkeypatch.setattr(runtime, "generate", generate)
    monkeypatch.setattr(
        model_selection,
        "get_settings",
        lambda: SimpleNamespace(gemini_api_key=SecretStr("test-only-key")),
    )
    session = Session()
    app = create_app()
    app.dependency_overrides[get_ctx] = lambda: Ctx(user_id, client_id, "builder", False, ())
    app.dependency_overrides[get_db] = lambda: session
    response = TestClient(app).post(
        f"/api/v1/agents/{agent_id}/runs", json={"input": "Check invoice"}
    )
    assert response.status_code == 201, response.text
    assert response.json()["status"] == "succeeded"
    assert response.json()["output"] == "Checked"
    assert response.json()["model"] == DEFAULT_MODEL
    assert response.json()["provider"] == "gemini"
    assert "system_prompt_snapshot" not in response.json()
    assert session.rows[0].client_id == client_id
    assert session.rows[0].triggered_by == user_id
    assert session.rows[1].type == "llm"
