from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest

from app.core.config import Settings
from app.integrations import langfuse


def _attributes(span: dict) -> dict[str, str]:
    return {item["key"]: item["value"]["stringValue"] for item in span["attributes"]}


def test_agent_trace_has_nested_generations_tools_and_usage():
    now = datetime.now(UTC)
    payload = langfuse.build_payload(
        run_id=uuid4(),
        agent_id=uuid4(),
        client_id=uuid4(),
        user_id=uuid4(),
        provider="gemini",
        model="gemini-3.5-flash-lite",
        status="succeeded",
        started_at=now,
        finished_at=now + timedelta(seconds=3),
        case_characters=32,
        response_characters=80,
        steps=[
            langfuse.TraceStep(
                seq=1,
                kind="llm",
                started_at=now + timedelta(seconds=1),
                duration_ms=500,
                input_summary={"message_count": 1, "available_tools": ["get_invoice"]},
                output_summary={"called_tools": ["get_invoice"], "response_characters": 0},
                input_tokens=120,
                output_tokens=30,
            ),
            langfuse.TraceStep(
                seq=2,
                kind="tool",
                started_at=now + timedelta(seconds=2),
                duration_ms=100,
                input_summary={"argument_count": 1},
                output_summary={"result_fields": 4, "error": False},
                tool_name="get_invoice",
            ),
        ],
        environment="development",
    )
    spans = payload["resourceSpans"][0]["scopeSpans"][0]["spans"]
    root, generation, tool = spans
    assert _attributes(root)["langfuse.observation.type"] == "agent"
    assert _attributes(generation)["langfuse.observation.type"] == "generation"
    assert _attributes(tool)["langfuse.observation.type"] == "tool"
    assert generation["parentSpanId"] == root["spanId"] == tool["parentSpanId"]
    assert _attributes(generation)["langfuse.observation.usage_details"] == (
        '{"input":120,"output":30}'
    )
    assert "gemini-3.5-flash-lite" == _attributes(generation)["langfuse.observation.model.name"]
    assert _attributes(root)["langfuse.environment"] == "development"
    assert "invoice contents" not in str(payload)


@pytest.mark.asyncio
async def test_export_uses_current_otlp_endpoint_and_does_not_raise_on_failure(monkeypatch):
    settings = Settings(
        database_url="postgresql+asyncpg://user:password@localhost/test",
        langfuse_public_key="pk-test",
        langfuse_secret_key="sk-test",
        langfuse_base_url="https://jp.cloud.langfuse.com",
    )
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(503, json={"error": "do not log this body"})

    original = httpx.AsyncClient

    def client_factory(*args, **kwargs):
        return original(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(langfuse.httpx, "AsyncClient", client_factory)
    await langfuse.export({"resourceSpans": []}, settings)
    assert len(requests) == 1
    assert str(requests[0].url) == "https://jp.cloud.langfuse.com/api/public/otel/v1/traces"
    assert requests[0].headers["x-langfuse-ingestion-version"] == "4"
    assert requests[0].headers["langfuse-project-id"] == "pk-test"
    assert requests[0].headers["Authorization"] == "Bearer sk-test"
