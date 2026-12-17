"""Audit attribution, failure visibility, privacy, and tenant query boundaries."""

import asyncio
from types import SimpleNamespace
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient
from sqlalchemy.sql.functions import count

from app import main
from app.api import audit, dependencies
from app.api.dependencies import get_ctx
from app.core import security
from app.core.audit import current_audit, identify_actor
from app.core.security import Ctx
from app.db.session import get_db
from app.modules.auth import service as auth_service


def local_app(monkeypatch, client_id):
    settings = main.get_settings().model_copy(update={"auth_enabled": False})
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    monkeypatch.setattr(dependencies, "get_settings", lambda: settings)
    app = main.create_app()

    class DB:
        async def scalar(self, statement):
            if isinstance(statement.selected_columns[0], count):
                return 0
            return SimpleNamespace(id=client_id, name="Tenant")

        async def scalars(self, statement):
            return SimpleNamespace(all=lambda: [])

    app.dependency_overrides[get_db] = lambda: DB()
    return app


def test_request_audit_uses_validated_context_and_never_copies_secrets(monkeypatch, audit_records):
    cid = uuid4()
    app = local_app(monkeypatch, cid)
    response = TestClient(app).get(
        "/api/v1/connections?token=query-secret",
        headers={
            "X-Client-Id": str(cid),
            "Authorization": "Bearer header-secret",
            "Cookie": "secret-cookie",
            "X-Request-Id": "forged-id",
        },
    )
    assert response.status_code == 200
    start, finish = audit_records
    assert start["event_type"] == "request_started"
    assert start["client_id"] is None
    assert finish["client_id"] == cid
    assert finish["actor_source"] == "development"
    assert finish["actor_user_id"] == main.get_settings().development_user_id
    assert finish["status_code"] == 200
    assert finish["duration_ms"] >= 0
    assert str(finish["request_id"]) == response.headers["X-Request-Id"]
    assert "secret" not in str(audit_records)
    assert "forged-id" not in str(audit_records)


def test_validation_and_unknown_routes_are_logged_without_raw_content(monkeypatch, audit_records):
    cid = uuid4()
    client = TestClient(local_app(monkeypatch, cid))
    result = client.post("/api/v1/clients", json={"name": "", "password": "body-secret"})
    assert result.status_code == 400
    assert audit_records[-1]["action"] == "POST /api/v1/clients"
    assert audit_records[-1]["outcome"] == "rejected"
    assert client.get("/api/v1/secret-in-path").status_code == 404
    assert audit_records[-1]["route"] == "<unmatched>"
    assert "secret" not in str(audit_records)


def test_unhandled_failure_still_logs_and_has_request_id(monkeypatch, audit_records):
    app = local_app(monkeypatch, uuid4())

    @app.get("/test-crash")
    async def crash():
        raise RuntimeError("password=must-never-be-logged")

    response = TestClient(app, raise_server_exceptions=False).get(
        "/test-crash", headers={"Origin": "https://arbitrary.example"}
    )
    assert response.status_code == 500
    assert audit_records[-1]["status_code"] == 500
    assert audit_records[-1]["outcome"] == "failed"
    assert response.headers["X-Request-Id"] == str(audit_records[-1]["request_id"])
    assert response.headers["Access-Control-Allow-Origin"] == "*"
    assert "must-never" not in str(audit_records)


def test_storage_failure_prevents_endpoint_execution(monkeypatch, audit_records):
    app = local_app(monkeypatch, uuid4())
    calls = []

    @app.post("/test-mutation")
    async def mutate():
        calls.append(True)

    async def unavailable(values):
        raise RuntimeError("private database details")

    monkeypatch.setattr(audit, "write_event", unavailable)
    response = TestClient(app).post(
        "/test-mutation", headers={"Origin": "https://arbitrary.example"}
    )
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "audit_unavailable"
    assert not calls
    assert response.headers["Access-Control-Allow-Origin"] == "*"


def test_audit_reads_are_scoped_and_non_admins_denied(monkeypatch, audit_records):
    cid, uid = uuid4(), uuid4()
    app = local_app(monkeypatch, cid)
    statements = []

    class DB:
        async def scalar(self, query):
            statements.append(query)
            return None

        async def scalars(self, query):
            statements.append(query)
            return SimpleNamespace(all=lambda: [])

    app.dependency_overrides[get_db] = lambda: DB()
    app.dependency_overrides[get_ctx] = lambda: Ctx(uid, cid, "admin", False, ())
    client = TestClient(app)
    assert client.get("/api/v1/audit-events").status_code == 200
    assert client.get("/api/v1/audit-events/123").status_code == 404
    assert all(cid in query.compile().params.values() for query in statements)
    assert client.get("/api/v1/audit-events?scope=platform").status_code == 403
    app.dependency_overrides[get_ctx] = lambda: Ctx(uid, cid, "builder", False, ())
    assert client.get("/api/v1/audit-events").status_code == 403
    app.dependency_overrides[get_ctx] = lambda: Ctx(uid, None, None, True, ())
    assert client.get("/api/v1/audit-events?scope=platform").status_code == 200
    assert "client_id =" not in str(statements[-1])


def test_failed_tenant_access_does_not_claim_unverified_tenant(monkeypatch, audit_records):
    cid, uid = uuid4(), uuid4()
    app = local_app(monkeypatch, cid)
    settings = main.get_settings().model_copy(update={"auth_enabled": True})
    monkeypatch.setattr(dependencies, "get_settings", lambda: settings)
    monkeypatch.setattr(security, "verify_token", lambda _: {"sub": str(uid)})

    class DB:
        async def execute(self, query):
            return SimpleNamespace(all=lambda: [(cid, "admin", "Tenant")])

    app.dependency_overrides[get_db] = lambda: DB()
    response = TestClient(app).get(
        "/api/v1/connections",
        headers={
            "Authorization": "Bearer test",
            "X-Client-Id": str(uuid4()),
        },
    )
    assert response.status_code == 403
    assert audit_records[-1]["actor_user_id"] == uid
    assert audit_records[-1]["client_id"] is None


async def test_concurrent_requests_do_not_mix_audit_identity(monkeypatch, audit_records):
    app = local_app(monkeypatch, uuid4())
    users = [uuid4(), uuid4()]
    ready = asyncio.Event()
    count = 0

    @app.get("/test-context/{index}")
    async def endpoint(index: int):
        nonlocal count
        identify_actor(users[index], "bearer")
        count += 1
        if count == 2:
            ready.set()
        await asyncio.wait_for(ready.wait(), timeout=2)
        return {"request_id": str(current_audit.get().request_id)}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        responses = await asyncio.gather(*(client.get(f"/test-context/{i}") for i in range(2)))
    finished = {
        str(row["request_id"]): row
        for row in audit_records
        if row["event_type"] == "request_finished"
    }
    for index, response in enumerate(responses):
        assert finished[response.json()["request_id"]]["actor_user_id"] == users[index]
    assert current_audit.get() is None


def test_auth_attempts_are_recorded_without_provider_payloads(monkeypatch, audit_records):
    settings = main.get_settings().model_copy(update={"auth_enabled": True})
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    app = main.create_app()
    uid = uuid4()

    async def signin(email, password):
        identify_actor(uid, "auth_provider")
        return {"access_token": "private-token", "user": {"id": str(uid)}}

    monkeypatch.setattr(auth_service, "signin", signin)
    response = TestClient(app).post(
        "/api/v1/auth/signin",
        json={
            "email": "test@example.com",
            "password": "private-password",
        },
    )
    assert response.status_code == 200
    assert audit_records[-1]["actor_user_id"] == uid
    assert audit_records[-1]["action"] == "POST /api/v1/auth/signin"
    assert "private-" not in str(audit_records)
