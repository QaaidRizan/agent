import asyncio
import json
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import httpx
import pytest

from app.core.model_catalog import DEFAULT_MODEL, ModelId, Provider
from app.integrations.llm import ModelConfig, ProviderError
from app.modules.runs.models import AgentRunAudit, Run, RunStep
from app.modules.runs.service import (
    finish_run,
    limit_step_output,
    record_agent_audit,
    record_step,
)
from app.runtime import run_agent as runtime

CONFIG = ModelConfig(Provider.GEMINI, DEFAULT_MODEL, "test-only-key", uuid4())


class FakeSession:
    def __init__(self):
        self.rows = []

    def add(self, row):
        self.rows.append(row)

    async def commit(self):
        pass

    async def refresh(self, row):
        if row.id is None:
            row.id = uuid4()
        if isinstance(row, Run):
            row.total_input_tokens = row.total_input_tokens or 0
            row.total_output_tokens = row.total_output_tokens or 0

    async def rollback(self):
        pass

    async def get(self, model, row_id):
        return next((row for row in self.rows if isinstance(row, model) and row.id == row_id), None)


async def test_run_audit_and_completion_commits_skip_unneeded_refreshes():
    db = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    row = await record_agent_audit(
        db,
        client_id=uuid4(),
        agent_id=uuid4(),
        run_id=uuid4(),
        seq=1,
        event_type="llm_request",
    )
    assert isinstance(row, AgentRunAudit)
    db.commit.assert_awaited_once()
    db.refresh.assert_not_awaited()

    db.commit.reset_mock()
    run = Run(id=uuid4(), finished_at=None)
    finished = await finish_run(db, run)
    assert finished is run and run.finished_at is not None
    db.commit.assert_awaited_once()
    db.refresh.assert_not_awaited()


@pytest.mark.asyncio
async def test_run_succeeds_and_records_llm_step(monkeypatch):
    async def answer(*args, **kwargs):
        return {
            "content": [{"type": "text", "text": "Invoice total is correct."}],
            "usage": {"input_tokens": 12, "output_tokens": 6},
            "stop_reason": "end_turn",
        }

    monkeypatch.setattr(runtime, "generate", answer)
    agent = SimpleNamespace(
        id=uuid4(),
        model="claude-test",
        internal_prompt="private",
        external_prompt="external",
        timeout_seconds=5,
        max_steps=2,
    )
    db = FakeSession()
    run = await runtime.run_agent(db, agent, [], uuid4(), uuid4(), "Check invoice", {}, CONFIG)
    assert run.status == "succeeded"
    assert run.total_input_tokens == 12
    assert [x.type for x in db.rows if isinstance(x, RunStep)] == ["llm"]
    assert "private" in run.system_prompt_snapshot
    assert run.model == CONFIG.model
    assert run.provider == CONFIG.provider
    assert run.model_selection_id == CONFIG.selection_id


@pytest.mark.asyncio
async def test_llm_receives_configured_write_method_and_path(monkeypatch):
    captured = {}

    async def answer(*args, **kwargs):
        captured["tools"] = args[3]
        return {
            "content": [{"type": "text", "text": "Ready."}],
            "usage": {},
            "stop_reason": "end_turn",
        }

    monkeypatch.setattr(runtime, "generate", answer)
    agent = SimpleNamespace(
        id=uuid4(),
        model="test-model",
        internal_prompt="",
        external_prompt="",
        timeout_seconds=5,
        max_steps=2,
    )
    tool = SimpleNamespace(
        id=uuid4(),
        name="update_order",
        description="Update the status and note for an order.",
        input_schema={"type": "object", "properties": {}},
        method="PUT",
        url_template="/orders/{orderId}",
        enabled=True,
    )

    await runtime.run_agent(
        FakeSession(), agent, [tool], uuid4(), uuid4(), "Update order ORD-1", {}, CONFIG
    )

    assert "Configured ERP operation: PUT /orders/{orderId}." in captured["tools"][0]["description"]


@pytest.mark.asyncio
async def test_run_stops_at_step_limit(monkeypatch):
    async def answer(*args, **kwargs):
        return {
            "content": [{"type": "tool_use", "id": "call-1", "name": "missing", "input": {}}],
            "usage": {},
            "stop_reason": "tool_use",
        }

    monkeypatch.setattr(runtime, "generate", answer)
    agent = SimpleNamespace(
        id=uuid4(),
        model="claude-test",
        internal_prompt="",
        external_prompt="",
        timeout_seconds=5,
        max_steps=1,
    )
    db = FakeSession()
    run = await runtime.run_agent(db, agent, [], uuid4(), uuid4(), "Check invoice", None, CONFIG)
    assert run.status == "max_steps"
    assert [x.type for x in db.rows if isinstance(x, RunStep)] == ["llm", "tool"]


def test_recorded_step_output_stays_under_64kb():
    output, truncated = limit_step_output({"data": "\\" * 100_000})
    assert truncated
    assert len(json.dumps(output).encode()) <= 64 * 1024


@pytest.mark.asyncio
async def test_record_step_redacts_nested_input_and_output():
    db = FakeSession()
    await record_step(
        db,
        run_id=uuid4(),
        seq=1,
        loop_no=1,
        type="tool",
        duration_ms=1,
        input={"nested": {"access_token": "private-input"}, "invoice_id": "INV-1"},
        output={"authorization": "private-output", "lines": [{"api_key": "private-key"}]},
    )
    step = db.rows[0]
    assert step.input["invoice_id"] == "INV-1"
    assert "private-" not in json.dumps({"input": step.input, "output": step.output})
    assert step.input["nested"]["access_token"] == "[REDACTED]"
    assert step.output_truncated is False


@pytest.mark.asyncio
async def test_run_timeout_is_persisted(monkeypatch):
    async def slow_answer(*args, **kwargs):
        await asyncio.sleep(1)

    monkeypatch.setattr(runtime, "generate", slow_answer)
    agent = SimpleNamespace(
        id=uuid4(),
        model="test-model",
        internal_prompt="",
        external_prompt="",
        timeout_seconds=0.01,
        max_steps=8,
    )
    db = FakeSession()
    run = await runtime.run_agent(db, agent, [], uuid4(), uuid4(), "Check", None, CONFIG)
    assert run.status == "timeout"
    assert run.error == "Run timed out"
    assert run.finished_at is not None


@pytest.mark.asyncio
async def test_run_timeout_during_step_commit_recovers_session(monkeypatch):
    async def answer(*args, **kwargs):
        return {
            "content": [{"type": "text", "text": "Order checked."}],
            "usage": {"input_tokens": 1, "output_tokens": 1},
            "stop_reason": "end_turn",
        }

    class InterruptedCommitSession(FakeSession):
        def __init__(self):
            super().__init__()
            self.interrupted = False
            self.needs_rollback = False
            self.rollbacks = 0

        async def commit(self):
            if self.needs_rollback:
                raise AssertionError("Commit attempted before rolling back interrupted transaction")
            if not self.interrupted and any(isinstance(row, RunStep) for row in self.rows):
                self.interrupted = True
                try:
                    await asyncio.sleep(0.1)
                except asyncio.CancelledError:
                    self.needs_rollback = True
                    raise

        async def rollback(self):
            self.rollbacks += 1
            self.needs_rollback = False

    monkeypatch.setattr(runtime, "generate", answer)
    agent = SimpleNamespace(
        id=uuid4(), internal_prompt="", external_prompt="", timeout_seconds=0.01, max_steps=2
    )
    db = InterruptedCommitSession()
    run = await runtime.run_agent(db, agent, [], uuid4(), uuid4(), "Check order", None, CONFIG)

    assert db.rollbacks == 1
    assert run.status == "timeout"
    assert run.error == "Run timed out"
    assert run.finished_at is not None


@pytest.mark.asyncio
async def test_run_failure_does_not_read_expired_agent_after_rollback(monkeypatch):
    class ExpiringAgent:
        def __init__(self):
            self._id = uuid4()
            self.expired = False
            self.internal_prompt = ""
            self.external_prompt = ""
            self.timeout_seconds = 5
            self.max_steps = 2

        @property
        def id(self):
            if self.expired:
                raise AssertionError("expired agent identity was accessed after rollback")
            return self._id

    agent = ExpiringAgent()

    class ExpiringSession(FakeSession):
        async def rollback(self):
            agent.expired = True

    async def fail(*args, **kwargs):
        raise RuntimeError("simulated run failure")

    monkeypatch.setattr(runtime, "generate", fail)
    db = ExpiringSession()
    run = await runtime.run_agent(db, agent, [], uuid4(), uuid4(), "Check", None, CONFIG)

    assert agent.expired
    assert run.status == "failed"
    finished = next(row for row in db.rows if isinstance(row, AgentRunAudit))
    assert finished.event_type == "run_finished"
    assert finished.agent_id == agent._id


@pytest.mark.parametrize("stop_reason", ["max_tokens", "blocked", "refusal"])
async def test_incomplete_response_does_not_execute_tools(monkeypatch, stop_reason):
    async def answer(*args, **kwargs):
        return {
            "content": [{"type": "tool_use", "id": "c", "name": "missing", "input": {}}],
            "stop_reason": stop_reason,
        }

    monkeypatch.setattr(runtime, "generate", answer)
    agent = SimpleNamespace(
        id=uuid4(), internal_prompt="", external_prompt="", timeout_seconds=5, max_steps=2
    )
    db = FakeSession()
    run = await runtime.run_agent(db, agent, [], uuid4(), uuid4(), "Check", None, CONFIG)
    assert run.status == "failed"
    assert [x.type for x in db.rows if isinstance(x, RunStep)] == ["llm"]


async def test_provider_error_is_saved_without_secret(monkeypatch):
    async def answer(*args, **kwargs):
        raise ProviderError("provider_rate_limited", "Provider quota or rate limit reached")

    monkeypatch.setattr(runtime, "generate", answer)
    agent = SimpleNamespace(
        id=uuid4(), internal_prompt="", external_prompt="", timeout_seconds=5, max_steps=2
    )
    run = await runtime.run_agent(FakeSession(), agent, [], uuid4(), uuid4(), "Check", None, CONFIG)
    assert run.status == "failed"
    assert run.error.startswith("provider_rate_limited:")
    assert CONFIG.api_key not in repr(CONFIG) + run.error


async def test_gemini_run_executes_invoice_tool_and_keeps_native_history(monkeypatch):
    from app.integrations import llm

    agent = SimpleNamespace(
        id=uuid4(),
        model="legacy-model",
        internal_prompt="",
        external_prompt="",
        timeout_seconds=5,
        max_steps=3,
    )
    tool = SimpleNamespace(
        id=uuid4(),
        name="recalculate_invoice_total",
        description="Calculate invoice total",
        enabled=True,
        scope="internal",
        handler_key="recalculate_invoice_total",
        connection_id=None,
        method=None,
        url_template=None,
        input_schema={"type": "object"},
    )
    native = {
        "role": "model",
        "parts": [
            {
                "thoughtSignature": "signature",
                "functionCall": {
                    "id": "call-1",
                    "name": tool.name,
                    "args": {"invoice": {"lines": [{"quantity": 2, "unitPrice": 10}], "total": 20}},
                },
            }
        ],
    }
    requests = []

    def handler(request):
        body = json.loads(request.content)
        requests.append(body)
        assert CONFIG.model in str(request.url)
        if len(requests) == 1:
            agent.model = ModelId.GPT_61_SOL
            return httpx.Response(
                200, json={"candidates": [{"content": native, "finishReason": "STOP"}]}
            )
        assert body["contents"][1] == native
        result = body["contents"][-1]["parts"][0]["functionResponse"]["response"]["result"]
        assert result["calculatedTotal"] == 20 and result["difference"] == 0
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {"parts": [{"text": "Invoice total is correct."}]},
                        "finishReason": "STOP",
                    }
                ]
            },
        )

    original = httpx.AsyncClient
    monkeypatch.setattr(
        llm.httpx,
        "AsyncClient",
        lambda **kwargs: original(transport=httpx.MockTransport(handler), **kwargs),
    )
    db = FakeSession()
    run = await runtime.run_agent(
        db, agent, [tool], uuid4(), uuid4(), "Check invoice", None, CONFIG
    )
    assert run.status == "succeeded"
    assert run.model == CONFIG.model
    steps = [x for x in db.rows if isinstance(x, RunStep)]
    assert [s.type for s in steps] == ["llm", "tool", "llm"]
    assert "signature" not in str([s.output for s in steps])


async def test_run_timing_logs_separate_request_audit_from_provider_time(monkeypatch, caplog):
    async def answer(*args, **kwargs):
        await kwargs["on_request"]("https://provider.example/generate", {"safe": "payload"})
        await asyncio.sleep(0.001)
        await kwargs["on_response"](200, {"content": []})
        return {
            "content": [{"type": "text", "text": "Done."}],
            "usage": {"input_tokens": 1, "output_tokens": 1},
            "stop_reason": "end_turn",
        }

    monkeypatch.setattr(runtime, "generate", answer)
    agent = SimpleNamespace(
        id=uuid4(), internal_prompt="", external_prompt="", timeout_seconds=5, max_steps=1
    )
    db = FakeSession()
    with caplog.at_level(logging.INFO, logger=runtime.__name__):
        run = await runtime.run_agent(db, agent, [], uuid4(), uuid4(), "Check", None, CONFIG)

    assert run.status == "succeeded"
    messages = [record.getMessage() for record in caplog.records]
    provider = next(message for message in messages if "phase=llm_provider_call" in message)
    audit = next(message for message in messages if "phase=llm_request_audit_persist" in message)
    assert "duration_ms=" in provider and "duration_ms=" in audit
    provider_ms = int(provider.rsplit("duration_ms=", 1)[1])
    llm_step = next(row for row in db.rows if isinstance(row, RunStep))
    assert llm_step.duration_ms == provider_ms
    assert "safe" not in " ".join(messages)


async def test_tool_duration_excludes_slow_audit_persistence(monkeypatch):
    class SlowAuditSession(FakeSession):
        async def commit(self):
            await asyncio.sleep(0.1)

    calls = 0

    async def answer(*args, **kwargs):
        nonlocal calls
        calls += 1
        await kwargs["on_request"]("https://provider.example/generate", {"safe": "payload"})
        if calls == 1:
            await kwargs["on_response"](200, {"content": []})
            return {
                "content": [{"type": "tool_use", "id": "call-1", "name": "lookup", "input": {}}],
                "usage": {},
                "stop_reason": "tool_use",
            }
        await kwargs["on_response"](200, {"content": []})
        return {
            "content": [{"type": "text", "text": "Done."}],
            "usage": {},
            "stop_reason": "end_turn",
        }

    async def execute(*args):
        await asyncio.sleep(0.001)
        return {"ok": True}

    monkeypatch.setattr(runtime, "generate", answer)
    monkeypatch.setattr(runtime, "execute_tool", execute)
    agent = SimpleNamespace(
        id=uuid4(), internal_prompt="", external_prompt="", timeout_seconds=5, max_steps=2
    )
    tool = SimpleNamespace(
        id=uuid4(),
        name="lookup",
        description="Lookup",
        input_schema={"type": "object"},
        enabled=True,
        scope="internal",
        handler_key="lookup",
        connection_id=None,
        method=None,
        url_template=None,
    )
    db = SlowAuditSession()

    run = await runtime.run_agent(db, agent, [tool], uuid4(), uuid4(), "Check", None, CONFIG)

    assert run.status == "succeeded"
    tool_step = next(row for row in db.rows if isinstance(row, RunStep) and row.type == "tool")
    assert tool_step.duration_ms < 50


async def test_groq_rejection_after_lookup_reaches_saved_run_audit(monkeypatch, caplog):
    from datetime import UTC, datetime

    from app.core.security import Ctx
    from app.modules.runs.schemas import AgentRunAuditPage
    from app.modules.runs.service import get_run_audit

    config = ModelConfig(Provider.GROQ, ModelId.GROQ_GPT_OSS_20B, "synthetic-key")
    agent = SimpleNamespace(
        id=uuid4(), internal_prompt="", external_prompt="", timeout_seconds=5, max_steps=4
    )
    lookup = SimpleNamespace(
        id=uuid4(),
        name="get_order",
        enabled=True,
        description="Lookup",
        scope="client",
        handler_key=None,
        connection_id=None,
        method="GET",
        url_template="/orders/{id}",
        input_schema={"type": "object"},
    )
    execute = AsyncMock(return_value={"status": "pending"})
    monkeypatch.setattr(runtime, "execute_tool", execute)
    monkeypatch.setattr(runtime, "export_run_trace", AsyncMock())
    client_id, user_id, db = uuid4(), uuid4(), FakeSession()
    requests = []

    def handler(request):
        messages = json.loads(request.content)["messages"]
        requests.append(messages)
        if len(requests) == 1:
            call = {
                "id": "call-1",
                "type": "function",
                "function": {"name": lookup.name, "arguments": '{"id":"example"}'},
            }
            reply = {"role": "assistant", "tool_calls": [call]}
            return httpx.Response(
                200, json={"choices": [{"message": reply, "finish_reason": "tool_calls"}]}
            )
        assert messages[-1]["tool_call_id"] == "call-1"
        assert json.loads(messages[-1]["content"]) == {"status": "pending"}
        return httpx.Response(
            400,
            json={
                "error": {
                    "code": "tool_use_failed",
                    "message": "Failed to call a function: private-test-marker",
                    "failed_generation": "private-test-marker",
                }
            },
        )

    original = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: original(transport=httpx.MockTransport(handler), **kwargs),
    )
    run = await runtime.run_agent(
        db, agent, [lookup], client_id, user_id, "Check order", None, config
    )
    assert run.status == "failed" and run.error.startswith("provider_request_failed:")
    assert len(requests) == 2
    execute.assert_awaited_once_with(lookup, {"id": "example"}, None)

    # Give the in-memory rows database defaults before exercising the real audit serializer.
    rows = [row for row in db.rows if isinstance(row, AgentRunAudit)]
    for row in rows:
        row.id = row.seq
        row.created_at = datetime.now(UTC)
    db.scalar = AsyncMock(return_value=run)
    db.scalars = AsyncMock(return_value=SimpleNamespace(all=lambda: rows))
    ctx = Ctx(user_id, client_id, "admin", False, ())
    audit = AgentRunAuditPage.model_validate(await get_run_audit(run.id, db, ctx))
    success, rejection = [e for e in audit.data if e.event_type == "llm_response"]
    assert success.status_code == 200 and "diagnostic_code" not in success.response_payload
    assert rejection.status_code == 400 and rejection.loop_no == 2
    assert rejection.run_id == run.id and rejection.client_id == client_id
    assert rejection.response_payload["error"] == "provider_request_failed"
    assert rejection.response_payload["diagnostic_code"] == "tool_call_invalid"
    assert "tool names" in rejection.response_payload["diagnostic_hint"]
    assert "private-test-marker" not in audit.model_dump_json() + run.error + caplog.text
    assert config.api_key not in audit.model_dump_json() + run.error + caplog.text
