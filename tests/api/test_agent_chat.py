"""Chat HTTP journey with a simulated executor. Never contact a model or ERP."""

import asyncio
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.dependencies import get_ctx
from app.core.config import get_settings
from app.core.security import Ctx
from app.db.session import get_db
from app.main import create_app
from app.modules.agent_chat import router, service
from app.modules.agent_chat.models import AgentChatTurn
from app.modules.agent_chat.schemas import CreateChat, PostMessage
from app.modules.runs.models import Run


def test_chat_is_explicitly_opt_in(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "agent_chat_enabled", False)
    paths = create_app().openapi()["paths"]
    assert not any("/chats" in path for path in paths)
    assert "/api/v1/agents/{agent_id}/runs" in paths
    monkeypatch.setattr(settings, "agent_chat_enabled", True)
    assert "/api/v1/agents/{agent_id}/chats" in create_app().openapi()["paths"]


def test_chat_routes_reject_viewers(monkeypatch):
    monkeypatch.setattr(get_settings(), "agent_chat_enabled", True)
    app = create_app()
    app.dependency_overrides[get_ctx] = lambda: Ctx(uuid4(), uuid4(), "viewer", False, ())
    app.dependency_overrides[get_db] = lambda: None
    client = TestClient(app)
    path = f"/api/v1/agents/{uuid4()}/chats"
    thread = f"{path}/{uuid4()}"
    assert client.get(path).status_code == 403
    assert client.post(path, json={}).status_code == 403
    assert client.get(thread).status_code == 403
    assert client.post(thread + "/archive").status_code == 403
    assert client.post(thread + "/messages", json=_say("hello")).status_code == 403


def _say(content: str) -> dict:
    return {"request_id": str(uuid4()), "content": content}


def _choose(proposal_id: str, decision: str = "approve") -> dict:
    return {"request_id": str(uuid4()), "decision": decision, "proposal_id": proposal_id}


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"content": "   "},
        {"content": "\x00"},
        {"content": "1" * 4001},
        {"decision": "approve"},
        {"decision": "yes", "proposal_id": str(uuid4())},
        {"proposal_id": str(uuid4())},
        {"content": "hi", "proposal_id": None},
        {"content": "yes", "decision": "approve", "proposal_id": str(uuid4())},
        {"content": "hi", "client_id": str(uuid4())},
        {"content": "hi", "approved": {}},
        {"content": "hi", "history": []},
        {"content": "hi", "owner_id": str(uuid4())},
        {"content": "password: fixture-only"},
        {"content": "authorization: Bearer dummy"},
        {"content": "https://sample:demo@example.invalid"},
    ],
)
def test_chat_body_excludes_untrusted_fields_and_credentials(body):
    with pytest.raises(ValidationError):
        PostMessage.model_validate({"request_id": uuid4(), **body})


def test_no_secrets_in_titles_or_approvals():
    with pytest.raises(ValidationError):
        CreateChat(title="API_key: not-a-real-secret")
    for proposal in (
        {},
        {"description": "OK?", "details": {"token": "fake"}},
        {"description": "Bearer dummy"},
        {"description": "?" * 1001},
        {"description": "OK?", "data": "a" * 16384},
    ):
        with pytest.raises(ValueError):
            service._validated_proposal(proposal)


@dataclass
class Stub:
    owner: Ctx
    other: Ctx
    agent_id: UUID
    another_agent: UUID
    calls: list = field(default_factory=list)
    writes: int = 0
    started: asyncio.Event = field(default_factory=asyncio.Event)
    release: asyncio.Event = field(default_factory=asyncio.Event)
    paused: bool = False
    user: Ctx | None = None

    @property
    def url(self):
        return f"/api/v1/agents/{self.agent_id}/chats"

    async def execute(self, db, ctx, agent_id, content, history, approved=None):
        self.calls.append((content, history, approved))
        if content == "rate":
            raise HTTPException(429, "private provider detail")
        if content == "unknown":
            raise RuntimeError("private provider detail")
        if content == "wrong owner":
            return {"content": "Not for this user", "run_id": uuid4()}
        if self.paused:
            self.started.set()
            await asyncio.wait_for(self.release.wait(), timeout=10)
        run = Run(
            client_id=ctx.client_id,
            agent_id=agent_id,
            triggered_by=ctx.user_id,
            input="Synthetic chat turn",
            context={},
            model="mock",
            status="succeeded",
            system_prompt_snapshot="",
        )
        db.add(run)
        await db.commit()
        if approved is not None:
            assert approved == PROPOSAL
            self.writes += 1
            return {"content": "Verified 85", "run_id": run.id}
        if content == "mismatch":
            return {"content": "Review the change.", "run_id": run.id, "proposal": PROPOSAL}
        if content == "unsafe":
            return {"content": "API key: do-not-store", "run_id": run.id}
        return {"content": "Lookup only", "run_id": run.id}


PROPOSAL = {
    "description": "Change quantity 95 to 85?",
    "intent": {"quantity": 85},
    "snapshot": "never-shown",
    "scope": "server-only",
}


@pytest.fixture
async def chat(monkeypatch):
    if os.getenv("RUN_AGENT_CHAT_DB_TESTS") != "1":
        pytest.skip("Opt in only on a disposable, migrated PostgreSQL chat_test_* database.")
    settings = get_settings()
    monkeypatch.setattr(settings, "agent_chat_enabled", True)
    monkeypatch.setattr(settings, "agent_chat_sandbox_writes", False)
    engine = create_async_engine(settings.database_url)
    assert engine.url.host in ("127.0.0.1", "::1", "localhost")
    assert engine.url.database and engine.url.database.startswith("chat_test_")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as con:

            async def tenant():
                return await con.scalar(
                    text("insert into app.clients (name) values ('Synthetic chat') returning id")
                )

            cid = await tenant()
            owner = Ctx(uuid4(), cid, "builder", False, ())
            other = Ctx(uuid4(), await tenant(), "builder", False, ())

            async def agent(name):
                return await con.scalar(
                    text(
                        "insert into app.agents (client_id, name, model) "
                        "values (:cid, :name, 'mock') returning id"
                    ),
                    {"cid": cid, "name": name},
                )

            stub = Stub(owner, other, await agent("One"), await agent("Two"))

        async def db():
            async with sessions() as session:
                yield session

        app = create_app()
        app.dependency_overrides[get_ctx] = lambda: stub.user or stub.owner
        app.dependency_overrides[get_db] = db
        monkeypatch.setattr(router, "execute_chat_turn", stub.execute)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield client, stub, sessions
    finally:
        await engine.dispose()


async def _new(client, stub):
    response = await client.post(stub.url, json={})
    assert response.status_code == 201, response.text
    assert response.json()["messages"] == []
    return f"{stub.url}/{response.json()['id']}"


async def test_resume_follow_up_owner_scope_and_cancel(chat):
    client, stub, _ = chat
    url = await _new(client, stub)
    path = url + "/messages"
    lookup = await client.post(path, json=_say("Read the order"))
    assert lookup.json()["title"] == "Read the order"
    assert lookup.json()["messages"][1]["run_id"]
    asked = await client.post(path, json=_say("mismatch"))
    assert stub.calls[-1][1] == [
        {"role": "user", "content": "Read the order"},
        {"role": "assistant", "content": "Lookup only"},
    ]
    assert "never-shown" not in asked.text and "server-only" not in asked.text
    reopened = (await client.get(url)).json()
    assert reopened == asked.json()
    assert len((await client.get(stub.url)).json()["data"]) == 1
    pending = reopened["pending_change"]["id"]
    for user in (stub.other, Ctx(uuid4(), stub.owner.client_id, "admin", False, ())):
        stub.user = user
        assert (await client.get(url)).status_code == 404
        assert (await client.post(path, json=_choose(pending))).status_code == 404
        assert (await client.post(url + "/archive")).status_code == 404
    assert (await client.get(stub.url)).json()["data"] == []
    stub.user = stub.owner
    other_url = url.replace(str(stub.agent_id), str(stub.another_agent))
    assert (await client.get(other_url)).status_code == 404
    other = await _new(client, stub)
    assert (await client.post(other + "/messages", json=_choose(pending))).status_code == 409
    assert (await client.post(path, json=_say("Yes, please!"))).status_code == 409
    declined = await client.post(path, json=_choose(pending, "decline"))
    assert declined.json()["pending_change"] is None
    assert "Cancelled" in declined.json()["messages"][-1]["content"]
    assert (await client.post(path, json=_choose(pending))).status_code == 409
    assert stub.writes == 0 and len(stub.calls) == 2


async def test_at_most_once_even_during_concurrent_requests(chat):
    client, stub, _ = chat
    url = await _new(client, stub)
    path = url + "/messages"
    asked = (await client.post(path, json=_say("mismatch"))).json()
    pending = asked["pending_change"]["id"]
    request = _choose(pending)
    request["last_message_id"] = asked["messages"][-1]["id"]
    assert (
        await client.post(path, json={**_say("different"), "last_message_id": None})
    ).status_code == 409
    stub.paused = True
    operation = asyncio.create_task(client.post(path, json=request))
    try:
        await asyncio.wait_for(stub.started.wait(), timeout=5)
        assert (await client.get(url)).json()["state"] == "running"
        assert (await client.post(path, json=request)).json()["state"] == "running"
        assert (await client.post(path, json=_choose(pending))).status_code == 409
        assert (await client.post(path, json=_say("another turn"))).status_code == 409
        assert (await client.post(url + "/archive")).status_code == 409
    finally:
        stub.release.set()
        finished = await operation
    assert finished.json()["messages"][-1]["content"] == "Verified 85"
    assert finished.json()["pending_change"] is None
    assert (await client.post(path, json=request)).json() == finished.json()
    assert (await client.post(path, json=_choose(pending))).status_code == 409
    assert (await client.post(path, json={**request, "decision": "decline"})).status_code == 409
    assert stub.writes == 1 and len(stub.calls) == 2


async def test_expiry_replacement_and_archive_invalidate_pending(chat):
    client, stub, sessions = chat
    url = await _new(client, stub)
    path = url + "/messages"

    async def propose():
        return (await client.post(path, json=_say("mismatch"))).json()["pending_change"]["id"]

    expired = await propose()
    async with sessions.begin() as db:
        await db.execute(
            text(
                "update app.agent_chats set pending_expires_at=now()-interval '1 second' "
                "where pending_id=:proposal"
            ),
            {"proposal": UUID(expired)},
        )
    assert (await client.get(url)).json()["pending_change"] is None
    assert (await client.post(path, json=_choose(expired))).status_code == 409
    replaced = await propose()
    await client.post(path, json=_say("I meant quantity instead"))
    assert (await client.post(path, json=_choose(replaced))).status_code == 409
    archived = await propose()
    assert (await client.post(url + "/archive")).json()["state"] == "archived"
    assert (await client.get(stub.url)).json()["data"] == []
    assert (await client.get(url)).json()["pending_change"] is None
    assert (await client.post(path, json=_choose(archived))).status_code == 409
    assert stub.writes == 0


@pytest.mark.parametrize("content", ["unknown", "unsafe", "wrong owner", "rate"])
async def test_untrusted_or_interrupted_results_do_not_replay(chat, content):
    client, stub, _ = chat
    path = (await _new(client, stub)) + "/messages"
    body = _say(content)
    response = await client.post(path, json=body)
    assert response.status_code == 200
    assert "private provider detail" not in response.text and "do-not-store" not in response.text
    assert response.json()["state"] == ("ready" if content == "rate" else "uncertain")
    assert (await client.post(path, json=body)).json() == response.json()
    if content != "rate":
        assert (await client.post(path, json=_say("hello"))).status_code == 409
    assert len(stub.calls) == 1


async def test_orphaned_turn_never_retries_and_history_is_bounded(chat, monkeypatch):
    client, stub, sessions = chat
    url = await _new(client, stub)
    cid = UUID(url.rsplit("/", 1)[1])
    body = _say("interrupted")
    async with sessions() as db:
        reserved = await service.reserve(db, stub.owner, stub.agent_id, cid, PostMessage(**body))
        assert isinstance(reserved, service.ReservedTurn)
    async with sessions.begin() as db:
        await db.execute(
            text("update app.agent_chat_turns set created_at=:old where chat_id=:cid"),
            {"old": datetime.now(UTC) - timedelta(minutes=12), "cid": cid},
        )
    assert (await client.get(url)).json()["state"] == "uncertain"
    assert (await client.post(url + "/messages", json=body)).json()["state"] == "uncertain"
    assert not stub.calls
    monkeypatch.setattr(service, "ACTIVE_LIMIT", 1)
    assert (await client.post(stub.url, json={})).status_code == 409
    assert (await client.post(url + "/archive")).status_code == 200
    new = await _new(client, stub)
    monkeypatch.setattr(service, "TURN_LIMIT", 2)
    for content in ("one", "two"):
        assert (await client.post(new + "/messages", json=_say(content))).status_code == 200
    assert (await client.post(new + "/messages", json=_say("three"))).status_code == 409
    assert (await client.get(new)).json()["state"] == "full"
    assert stub.calls[0][1] == []


async def test_real_chat_pipeline_over_http_with_only_external_io_stubbed(chat, monkeypatch):
    """The API, runtime, saved model, audit, policy and database are real; transports are not."""
    from copy import deepcopy

    from pydantic import SecretStr

    from app.modules.agent_chat import execution
    from app.modules.agent_chat import purchase_order as po
    from app.modules.agents.model_selection import save_selection
    from app.modules.agents.models import AgentTool
    from app.modules.connections.models import Connection
    from app.modules.tools.models import Tool
    from app.runtime import chat as runtime

    client, stub, sessions = chat
    settings = get_settings()
    cid, aid = stub.owner.client_id, stub.agent_id
    actor = Ctx(settings.development_user_id, cid, "admin", False, ())
    stub.user = actor
    for attribute, value in {
        "auth_enabled": False,
        "agent_chat_sandbox_writes": True,
        "allow_insecure_local_connections": True,
        "groq_api_key": SecretStr("synthetic"),
    }.items():
        monkeypatch.setattr(settings, attribute, value)
    for key, value in {
        "CLIENT": cid,
        "AGENT": aid,
        "CONNECTION": uuid4(),
        "WRITE": uuid4(),
        "READ": uuid4(),
        "DESTINATION": "https://synthetic.invalid",
    }.items():
        monkeypatch.setattr(po, key, value)
    async with sessions.begin() as db:
        await save_selection(db, actor, aid, "openai/gpt-oss-20b")
        db.add(
            Connection(
                id=po.CONNECTION,
                client_id=cid,
                name="Fixture connection",
                base_url=po.DESTINATION,
                auth_type="bearer",
                encrypted_secret="unused",
            )
        )
        await db.flush()
        for identifier, method, kind in [(po.READ, "GET", "read"), (po.WRITE, "PUT", "write")]:
            props = {"purchase_order_id": {"type": "string"}}
            if kind == "write":
                props.update({k: {"type": "string"} for k in (*po.FIELDS, "supplier_id")})
                props["lines"] = {"type": "array", "items": {"type": "object", "properties": {}}}
            db.add(
                Tool(
                    id=identifier,
                    client_id=cid,
                    connection_id=po.CONNECTION,
                    method=method,
                    scope="client",
                    type=kind,
                    name=f"{kind}_order",
                    description="Synthetic order",
                    input_schema={"type": "object", "properties": props, "required": list(props)},
                    url_template=po.ROUTE,
                    response_fields=[],
                )
            )
            await db.flush()
            db.add(AgentTool(agent_id=aid, tool_id=identifier))
    oid = str(uuid4())
    record = {
        "id": oid,
        "organizationId": str(uuid4()),
        "supplierId": str(uuid4()),
        "orderDate": "2026-09-10",
        "status": "DRAFT",
        "updatedAt": "v1",
        "currency": "USD",
        "orderNumber": "FIXTURE-01",
        "discountTotal": "0.00",
        "taxTotal": "5.00",
        "subtotal": "150.00",
        "total": "155.00",
        "lines": [
            {
                "id": str(uuid4()),
                "purchaseOrderId": oid,
                "lineNumber": 1,
                "productId": str(uuid4()),
                "unit": "pc",
                "quantity": "2.000",
                "agreedUnitPrice": "75.000",
                "priceId": None,
                "supplierProductId": None,
                "agreedTerms": {"version": 1},
            }
        ],
    }
    methods = []
    rounds = []

    async def provider(config, prompt, messages, definitions, on_response):
        assert "write_order" not in {tool["name"] for tool in definitions}
        rounds.append(messages[0]["content"])
        await on_response(200, {"discard": "private provider body"})
        if len(rounds) == 1:
            return {
                "content": [{"type": "text", "text": "What is the new date?"}],
                "stop_reason": "end_turn",
            }
        intent = {
            "purchase_order_id": oid,
            "field": "order_date",
            "current": "2026-08-10",
            "target": "2026-12-15",
        }
        return {
            "content": [{"type": "tool_use", "id": "fake", "name": po.PREVIEW, "input": intent}],
            "stop_reason": "tool_use",
        }

    async def erp(tool, args, connection):
        assert connection.id == po.CONNECTION and args["purchase_order_id"] == oid
        methods.append(tool.method)
        if tool.method == "PUT":
            record["orderDate"] = args["order_date"]
            record["updatedAt"] = "v3"
        return deepcopy(record)

    monkeypatch.setattr(runtime, "generate", provider)
    monkeypatch.setattr(runtime, "execute_tool", erp)
    monkeypatch.setattr(router, "execute_chat_turn", execution.execute_chat_turn)
    url = await _new(client, stub)
    path = url + "/messages"
    first = await client.post(path, json=_say(f"Review my draft order {oid}"))
    assert "new date" in first.json()["messages"][-1]["content"], first.text
    content = f"Change order {oid} order date from 2026-08-10 to 2026-12-15."
    proposal = await client.post(path, json=_say(content))
    assert "Review my draft order" in rounds[-1] and "new date" in rounds[-1]
    assert methods == ["GET"], proposal.text
    pending = proposal.json()["pending_change"]
    assert all(v in pending["description"] for v in (oid, "2026-09-10", "2026-12-15"))
    # Someone else edited this order; approval must not replay the old mutation.
    record["updatedAt"] = "v2"
    stale = await client.post(path, json=_choose(pending["id"]))
    assert stale.json()["pending_change"] is None and methods == ["GET", "GET"]
    new = (await client.post(path, json=_say(content))).json()
    decision = _choose(new["pending_change"]["id"])
    verified = await client.post(path, json=decision)
    assert "Verified" in verified.json()["messages"][-1]["content"], verified.text
    assert (await client.post(path, json=decision)).json() == verified.json()
    assert methods == ["GET", "GET", "GET", "GET", "PUT", "GET"]
    assert record["orderDate"] == "2026-12-15" and len(rounds) == 3
    reopened = (await client.get(url)).json()
    assert reopened == verified.json()
    replies = [r for r in reopened["messages"] if r["role"] == "assistant"]
    assert len({r["run_id"] for r in replies}) == 5
    for reply in replies:
        run_url = "/api/v1/runs/" + reply["run_id"]
        run = await client.get(run_url)
        audit = await client.get(run_url + "/audit")
        assert run.status_code == audit.status_code == 200
        assert run.json()["status"] == "succeeded"
        assert audit.json()["data"][-1]["event_type"] == "run_finished"
        for private in (oid, "private provider body", "Review my draft order", "2026-12-15"):
            assert private not in run.text and private not in audit.text

    # An exact typed command is the only deterministic direct path. It still has
    # the same tenant, tool, destination, DRAFT, replay and post-write checks.
    command = _say(f"/change {oid} order_date from 2026-12-15 to 2026-12-16")
    direct = await client.post(path, json=command)
    assert direct.json()["pending_change"] is None
    assert "Verified" in direct.json()["messages"][-1]["content"], direct.text
    assert (await client.post(path, json=command)).json() == direct.json()
    assert record["orderDate"] == "2026-12-16"
    assert methods[-3:] == ["GET", "PUT", "GET"] and methods.count("PUT") == 2
    wrong = _say(f"/change {oid} order_date from 2026-12-14 to 2026-12-17")
    mismatch = (await client.post(path, json=wrong)).json()
    assert "2026-12-16" in mismatch["pending_change"]["description"]
    assert methods.count("PUT") == 2
    monkeypatch.setattr(settings, "agent_chat_sandbox_writes", False)
    decline_scope = _choose(mismatch["pending_change"]["id"])
    assert (await client.post(path, json=decline_scope)).json()["pending_change"] is None
    stopped = _say(f"/change {oid} order_date from 2026-12-16 to 2026-12-17")
    denied = await client.post(path, json=stopped)
    assert "No ERP update was sent" in denied.json()["messages"][-1]["content"]
    assert record["orderDate"] == "2026-12-16" and methods.count("PUT") == 2 and len(rounds) == 3


def test_default_settings_and_input_limits():
    from app.core.config import Settings

    assert Settings.model_fields["agent_chat_enabled"].default is False
    assert Settings.model_fields["agent_chat_sandbox_writes"].default is False
    assert CreateChat(title="  ").title is None
    assert PostMessage(request_id=uuid4(), content="Basic order details").content
    rows = [
        AgentChatTurn(user_text=str(index), assistant_text=f"answer {index}") for index in range(16)
    ]
    context = service._history(rows)
    assert len(context) == 24 and context[0]["content"] == "4"
    rows[-1].user_text = "x" * 4000
    rows[-1].assistant_text = "y" * 4000
    rows[-2].user_text = "x" * 4000
    rows[-2].assistant_text = "y" * 4000
    assert len(service._history(rows)) == 4
