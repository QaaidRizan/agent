"""Saved configuration checks exercise HTTP, permissions and SQL without live services."""

from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.api.dependencies import get_ctx
from app.core.model_catalog import ModelId, Provider
from app.core.security import Ctx
from app.db.session import get_db
from app.main import create_app
from app.modules.agents import model_selection
from app.modules.agents.models import Agent, ModelSelection
from app.modules.connections.models import Connection
from app.modules.tools.models import Tool


class SavedConfig:
    """Only SELECT is supported. SQL must always scope saved records to this tenant."""

    def __init__(self):
        self.client_id, self.agent_id = uuid4(), uuid4()
        self.agent = Agent(id=self.agent_id, enabled=True, internal_prompt="private-prompt")
        self.selection = ModelSelection(
            id=uuid4(), provider=Provider.GROQ, model=ModelId.GROQ_GPT_OSS_20B
        )
        self.tools = []
        self.active_connections = []
        self.reads = []

    def inspect(self, stmt):
        assert stmt.is_select
        entity = stmt.column_descriptions[0]["entity"]
        self.reads.append(entity)
        params = stmt.compile().params.values()
        assert self.client_id in params
        if entity is not Connection:
            assert self.agent_id in params
        return entity

    async def scalar(self, stmt):
        return {Agent: self.agent, ModelSelection: self.selection}[self.inspect(stmt)]

    async def scalars(self, stmt):
        entity = self.inspect(stmt)
        if entity is Connection:
            assert list(stmt.selected_columns.keys()) == ["id"]
            assert "connections.enabled IS true" in str(stmt)
            return SimpleNamespace(all=lambda: self.active_connections)
        assert entity is Tool
        assert "tools.client_id =" in str(stmt) and "tools.scope =" in str(stmt)
        return SimpleNamespace(all=lambda: self.tools)


@pytest.fixture
def preflight(monkeypatch):
    state = SavedConfig()
    state.role = "builder"
    state.key = SecretStr("private-provider-key")

    async def forbid_outbound(*args, **kwargs):
        pytest.fail("Preflight must not send an HTTP request")

    monkeypatch.setattr(httpx.AsyncClient, "send", forbid_outbound)
    monkeypatch.setattr(
        model_selection, "get_settings", lambda: SimpleNamespace(groq_api_key=state.key)
    )
    app = create_app()
    app.dependency_overrides[get_ctx] = lambda: Ctx(uuid4(), state.client_id, state.role, False, ())
    app.dependency_overrides[get_db] = lambda: state
    with TestClient(app) as client:
        state.check = lambda: client.get(f"/api/v1/agents/{state.agent_id}/run-preflight")
        yield state


def erp_tool():
    return Tool(
        name="update_purchase_order",
        scope="client",
        enabled=True,
        method="PUT",
        type="write",
        connection_id=uuid4(),
        url_template="/private-route/{id}",
        response_fields=[],
        input_schema={
            "type": "object",
            "properties": {"id": {"type": "string"}},
            "required": ["id"],
        },
    )


def test_saved_configuration_does_not_run_tools_or_use_real_secrets(preflight):
    tool = erp_tool()
    preflight.tools = [
        tool,
        Tool(
            scope="internal",
            enabled=True,
            name="recalculate_invoice_total",
            handler_key="recalculate_invoice_total",
            input_schema={
                "type": "object",
                "properties": {"invoice": {"type": "object"}},
                "required": ["invoice"],
            },
        ),
        Tool(enabled=False, scope="client", name=tool.name, input_schema={}),
    ]
    preflight.active_connections = [tool.connection_id]
    response = preflight.check()
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"ready": True, "issues": []}
    assert preflight.reads == [Agent, ModelSelection, Tool, Connection]


def test_tools_are_optional(preflight):
    assert preflight.check().json() == {"ready": True, "issues": []}
    assert Connection not in preflight.reads


@pytest.mark.parametrize(
    ("problem", "expected"),
    [
        ("disabled", "agent_disabled"),
        ("no_selection", "model_not_selected"),
        ("mismatch", "model_selection_invalid"),
        ("unknown_provider", "model_selection_invalid"),
        ("blank_key", "provider_not_configured"),
    ],
)
def test_model_and_agent_issues(preflight, problem, expected):
    if problem == "disabled":
        preflight.agent.enabled = False
    elif problem == "no_selection":
        preflight.selection = None
    elif problem == "mismatch":
        preflight.selection.model = ModelId.GPT_6_ASTRA
    elif problem == "unknown_provider":
        preflight.selection.provider = "private-provider"
    else:
        preflight.key = SecretStr("   ")
    response = preflight.check()
    assert response.status_code == 200
    assert "private-" not in response.text
    data = response.json()
    assert data["ready"] is False
    assert [issue["code"] for issue in data["issues"]] == [expected]


def test_accumulates_safe_issues_without_returning_saved_values(preflight):
    first, second = erp_tool(), erp_tool()
    first.url_template = "/private-route/{private_parameter}"
    preflight.tools = [first, second]
    preflight.agent.enabled = False
    response = preflight.check()
    assert response.status_code == 200
    data = response.json()
    assert not data["ready"]
    assert {item["code"] for item in data["issues"]} == {
        "agent_disabled",
        "duplicate_tool_names",
        "tool_config_invalid",
        "connection_unavailable",
    }
    assert all(set(item) == {"code", "message"} and item["message"] for item in data["issues"])
    assert "private" not in response.text
    assert str(first.connection_id) not in response.text


@pytest.mark.parametrize(
    "schema",
    [
        {},
        {"type": "object", "properties": {"id": {"type": ["private-type"]}}},
        {
            "type": "object",
            "properties": {"id": {"type": "string"}},
            "required": ["id", "private_undefined"],
        },
    ],
)
def test_invalid_schema_is_a_safe_report_not_an_exception(preflight, schema):
    tool = erp_tool()
    tool.input_schema = schema
    preflight.tools = [tool]
    preflight.active_connections = [tool.connection_id]
    response = preflight.check()
    assert response.status_code == 200
    assert response.json()["issues"][0]["code"] == "tool_config_invalid"
    assert "private" not in response.text


def test_same_authorization_as_starting_a_run(preflight):
    preflight.role = "viewer"
    assert preflight.check().status_code == 403
    assert not preflight.reads
    preflight.role = "builder"
    preflight.agent = None
    assert preflight.check().status_code == 404
    assert preflight.reads == [Agent]
