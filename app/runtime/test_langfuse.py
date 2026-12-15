import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.core.config import Settings
from app.runtime import run_agent as runtime


@pytest.mark.asyncio
async def test_run_trace_uses_summaries_without_case_or_erp_content(monkeypatch):
    now = datetime.now(UTC)
    run_id = uuid4()
    settings = Settings(
        database_url="postgresql+asyncpg://user:password@localhost/test",
        langfuse_public_key="pk-test",
        langfuse_secret_key="sk-test",
        langfuse_base_url="https://jp.cloud.langfuse.com",
    )
    monkeypatch.setattr(runtime, "get_settings", lambda: settings)
    captured = []

    async def fake_export(payload, unused_settings):
        captured.append(payload)

    monkeypatch.setattr(runtime.langfuse, "export", fake_export)
    step = SimpleNamespace(
        seq=1,
        type="llm",
        input={"messageCount": 1, "toolNames": ["get_invoice"]},
        output={
            "text": "sensitive ERP invoice contents",
            "toolCalls": [{"name": "get_invoice", "arguments": {"secret": "sensitive argument"}}],
            "stopReason": "tool_use",
        },
        duration_ms=200,
        created_at=now + timedelta(seconds=1),
        output_truncated=False,
        tool_name=None,
        input_tokens=10,
        output_tokens=5,
        error=None,
    )

    class Result:
        def all(self):
            return [step]

    class Db:
        async def scalars(self, query):
            return Result()

    row = SimpleNamespace(
        id=run_id,
        client_id=uuid4(),
        provider="gemini",
        model="gemini-3.5-flash-lite",
        status="succeeded",
        started_at=now,
        finished_at=now + timedelta(seconds=2),
        input="private case description",
        output="sensitive final answer",
    )
    await runtime.export_run_trace(Db(), row, uuid4(), uuid4())
    body = json.dumps(captured[0])
    assert "private case description" not in body
    assert "sensitive ERP invoice contents" not in body
    assert "sensitive argument" not in body
    assert "sensitive final answer" not in body
    assert "get_invoice" in body
