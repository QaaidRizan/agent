"""Manual run triggers are optional, non-executable, tenant-owned canvas metadata."""

import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from sqlalchemy import text

from app.api.dependencies import get_ctx
from app.core.security import Ctx
from app.db.session import SessionLocal, get_db
from app.main import create_app
from app.modules.agents.schemas import CreateAgent, UpdateAgent

PLACED = {"connected": False, "x": 0, "y": 950}
CONNECTED = {"connected": True, "x": 1100, "y": 47.5}


def test_manual_trigger_omission_and_removal_are_distinct():
    assert CreateAgent(name="Old client").manual_run_trigger is None
    assert "manual_run_trigger" not in UpdateAgent(name="Rename").model_dump(exclude_unset=True)
    assert UpdateAgent(manual_run_trigger=None).model_dump(exclude_unset=True) == {
        "manual_run_trigger": None
    }
    with pytest.raises(ValidationError):
        UpdateAgent(tool_ids=None)


@pytest.mark.parametrize(
    "trigger",
    [
        {},
        {"connected": False, "x": 1},
        {**PLACED, "x": -1},
        {**PLACED, "x": 1100.1},
        {**PLACED, "y": -0.1},
        {**PLACED, "y": 951},
        {**PLACED, "y": float("nan")},
        {**PLACED, "x": float("inf")},
        {**PLACED, "x": "32"},
        {**PLACED, "x": False},
        {**PLACED, "connected": "true"},
        {**PLACED, "tool_id": str(uuid4())},
    ],
)
def test_manual_trigger_rejects_invalid_or_unrelated_data(trigger):
    with pytest.raises(ValidationError):
        CreateAgent(name="Test", manual_run_trigger=trigger)
    with pytest.raises(ValidationError):
        UpdateAgent(manual_run_trigger=trigger)


def test_viewer_cannot_save_manual_trigger():
    app = create_app()
    app.dependency_overrides[get_ctx] = lambda: Ctx(uuid4(), uuid4(), "viewer", False, ())
    app.dependency_overrides[get_db] = lambda: None
    client = TestClient(app)
    body = {"manual_run_trigger": CONNECTED}
    assert client.post("/api/v1/agents", json={"name": "Demo", **body}).status_code == 403
    assert client.patch(f"/api/v1/agents/{uuid4()}", json=body).status_code == 403


@pytest.mark.skipif(
    os.environ.get("RUN_AGENT_TRIGGER_DB_TESTS") != "1",
    reason="Requires an isolated migrated PostgreSQL database",
)
async def test_agent_trigger_round_trip_and_tenant_isolation():
    """Real API + fresh session per request; roll back all synthetic records."""
    app = create_app()
    async with SessionLocal.kw["bind"].connect() as conn:
        outer = await conn.begin()
        try:
            client_id = await conn.scalar(
                text("insert into app.clients (name) values ('Trigger fixture') returning id")
            )
            ctx = Ctx(uuid4(), client_id, "builder", False, ())

            async def session():
                async with SessionLocal(bind=conn, join_transaction_mode="create_savepoint") as db:
                    yield db

            app.dependency_overrides[get_db] = session
            app.dependency_overrides[get_ctx] = lambda: ctx
            tool_id = await conn.scalar(
                text("select id from app.tools where scope='internal' limit 1")
            )
            assert tool_id is not None
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                created = await client.post(
                    "/api/v1/agents",
                    json={
                        "name": "Canvas fixture",
                        "manual_run_trigger": PLACED,
                        "tool_ids": [str(tool_id)],
                    },
                )
                assert created.status_code == 201, created.text
                agent_id = created.json()["id"]
                path = f"/api/v1/agents/{agent_id}"
                assert created.json()["manual_run_trigger"] == PLACED
                assert (await client.get(path)).json()["manual_run_trigger"] == PLACED
                changed = await client.patch(path, json={"manual_run_trigger": CONNECTED})
                assert changed.status_code == 200, changed.text
                assert changed.json()["manual_run_trigger"] == CONNECTED
                renamed = await client.patch(path, json={"name": "Renamed"})
                assert renamed.json()["manual_run_trigger"] == CONNECTED
                assert (await client.get(path)).json()["manual_run_trigger"] == CONNECTED
                listing = (await client.get("/api/v1/agents")).json()["data"]
                assert [r["manual_run_trigger"] for r in listing] == [CONNECTED]
                assert [tool["id"] for tool in listing[0]["tools"]] == [str(tool_id)]
                assert "internal_prompt" not in listing[0]

                owner = ctx
                ctx = Ctx(uuid4(), uuid4(), "builder", False, ())
                assert (await client.get(path)).status_code == 404
                removed = await client.patch(path, json={"manual_run_trigger": None})
                assert removed.status_code == 404
                ctx = owner
                assert (await client.get(path)).json()["manual_run_trigger"] == CONNECTED
                removed = await client.patch(path, json={"manual_run_trigger": None})
                assert removed.status_code == 200
                assert removed.json()["manual_run_trigger"] is None
                assert (await client.get(path)).json()["manual_run_trigger"] is None
                assert [tool["id"] for tool in removed.json()["tools"]] == [str(tool_id)]
                assert await conn.scalar(
                    text("select manual_run_trigger is null from app.agents where id = :agent_id"),
                    {"agent_id": agent_id},
                )
        finally:
            await outer.rollback()
