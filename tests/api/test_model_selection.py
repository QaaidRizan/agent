"""Catalog contract, selection authorization, and provider preflight."""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.api.dependencies import get_ctx
from app.core.model_catalog import DEFAULT_MODEL, MODELS, ModelId, Provider
from app.core.security import Ctx
from app.db.session import get_db
from app.main import create_app
from app.modules.agents import model_selection, service
from app.modules.agents.schemas import ModelSelectionRequest


def test_catalog_filters_and_never_returns_keys(monkeypatch):
    monkeypatch.setattr(
        model_selection,
        "get_settings",
        lambda: SimpleNamespace(
            gemini_api_key=SecretStr("server-secret"),
            openai_api_key=None,
            anthropic_api_key=None,
            deepseek_api_key=None,
            groq_api_key=SecretStr("groq-secret"),
        ),
    )
    app = create_app()
    app.dependency_overrides[get_ctx] = lambda: Ctx(uuid4(), uuid4(), "viewer", False, ())
    client = TestClient(app)
    providers = client.get("/api/v1/model-providers")
    assert providers.status_code == 200
    assert {p["provider"] for p in providers.json()["data"]} == set(Provider)
    assert {p["provider"] for p in providers.json()["data"] if p["configured"]} == {
        "gemini",
        "groq",
    }
    assert all(p["credential_scope"] == "server" for p in providers.json()["data"])
    response = client.get("/api/v1/model-catalog?provider=gemini&free_only=true")
    assert response.status_code == 200
    models = response.json()["data"]
    assert models
    assert all(
        m["free_tier"] and m["provider"] == "gemini" and m["credentials_configured"] for m in models
    )
    assert [m["id"] for m in models if m["recommended"]] == [DEFAULT_MODEL]
    groq_response = client.get("/api/v1/model-catalog?provider=groq&free_only=true")
    assert groq_response.status_code == 200
    groq_models = groq_response.json()["data"]
    assert {m["id"] for m in groq_models} == {
        ModelId.GROQ_GPT_OSS_20B,
        ModelId.GROQ_GPT_OSS_120B,
    }
    assert all(m["free_tier"] and m["credentials_configured"] for m in groq_models)
    assert client.get("/api/v1/model-catalog?provider=openai&free_only=true").json()["data"] == []
    assert "server-secret" not in response.text + providers.text
    assert "groq-secret" not in groq_response.text + providers.text
    assert set(app.openapi()["components"]["schemas"]["ModelId"]["enum"]) == {m.id for m in MODELS}


def test_selection_rejects_unknown_model_and_provider_mismatch():
    for model, provider in [("invented", Provider.GEMINI), (DEFAULT_MODEL, Provider.OPENAI)]:
        with pytest.raises(HTTPException) as error:
            model_selection.validate_selection(model, provider)
        assert error.value.status_code == 422


async def test_foreign_agent_cannot_read_or_write_selection():
    class Session:
        async def scalar(self, statement):
            # Ownership lookup includes both the requested agent and current tenant.
            params = statement.compile().params
            assert ctx.client_id in params.values()
            assert foreign_agent in params.values()
            return None

    ctx = Ctx(uuid4(), uuid4(), "builder", False, ())
    foreign_agent = uuid4()
    body = ModelSelectionRequest(provider=Provider.GEMINI, model=DEFAULT_MODEL)
    for operation in (
        service.get_model_selection(foreign_agent, Session(), ctx),
        service.set_model_selection(foreign_agent, body, Session(), ctx),
    ):
        with pytest.raises(HTTPException) as error:
            await operation
        assert error.value.status_code == 404


async def test_missing_key_rejects_run_before_inference(monkeypatch):
    cid, aid = uuid4(), uuid4()

    class Session:
        async def scalar(self, statement):
            params = statement.compile().params
            assert cid in params.values() and aid in params.values()
            return SimpleNamespace(id=uuid4(), provider="openai", model=ModelId.GPT_61_SOL)

    monkeypatch.setattr(
        model_selection, "get_settings", lambda: SimpleNamespace(openai_api_key=None)
    )
    with pytest.raises(HTTPException) as error:
        await model_selection.execution_config(Session(), cid, aid)
    assert error.value.status_code == 409
    assert error.value.detail["code"] == "provider_not_configured"


@pytest.mark.parametrize("method", ["put", "get"])
def test_model_selection_role_and_tenant_routes(method):
    class Session:
        async def scalar(self, statement):
            return None

    app = create_app()
    app.dependency_overrides[get_ctx] = lambda: Ctx(uuid4(), uuid4(), "viewer", False, ())
    app.dependency_overrides[get_db] = lambda: Session()
    client = TestClient(app)
    url = f"/api/v1/agents/{uuid4()}/model-selection"
    response = (
        client.put(url, json={"provider": "gemini", "model": DEFAULT_MODEL})
        if method == "put"
        else client.get(url)
    )
    assert response.status_code == (403 if method == "put" else 404)
