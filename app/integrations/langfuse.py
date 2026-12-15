"""Optional Langfuse OTLP/HTTP export using the existing httpx dependency.

Only structural summaries leave the backend. Prompts, case text, ERP values,
tool arguments, provider payloads, and credentials are never included.
"""

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from secrets import token_hex
from urllib.parse import urlsplit
from uuid import UUID

import httpx

from app.core.config import Settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TraceStep:
    seq: int
    kind: str
    started_at: datetime
    duration_ms: int
    input_summary: dict
    output_summary: dict
    tool_name: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    error: bool = False


def configured(settings: Settings) -> bool:
    """Trace only when all three project settings are supplied."""
    return bool(
        settings.langfuse_public_key
        and settings.langfuse_public_key.get_secret_value()
        and settings.langfuse_secret_key
        and settings.langfuse_secret_key.get_secret_value()
        and settings.langfuse_base_url
    )


def _attribute(key: str, value: str) -> dict:
    return {"key": key, "value": {"stringValue": value}}


def _json_attribute(key: str, value: dict) -> dict:
    return _attribute(key, json.dumps(value, separators=(",", ":"), ensure_ascii=False))


def _nanos(value: datetime) -> str:
    return str(int(value.timestamp() * 1_000_000_000))


def build_payload(
    *,
    run_id: UUID,
    agent_id: UUID,
    client_id: UUID,
    user_id: UUID,
    provider: str,
    model: str,
    status: str,
    started_at: datetime,
    finished_at: datetime,
    case_characters: int,
    response_characters: int,
    steps: list[TraceStep],
    environment: str,
) -> dict:
    trace_id = token_hex(16)
    root_id = token_hex(8)
    common = [
        _attribute("langfuse.trace.name", "run-agent"),
        _attribute("langfuse.user.id", str(user_id)),
        _attribute("langfuse.environment", environment),
        _attribute("langfuse.trace.metadata.client_id", str(client_id)),
        _attribute("langfuse.trace.metadata.agent_id", str(agent_id)),
        _attribute("langfuse.trace.metadata.run_id", str(run_id)),
    ]
    root_attributes = [
        *common,
        _attribute("langfuse.observation.type", "agent"),
        _attribute("langfuse.observation.metadata.provider", provider),
        _attribute("langfuse.observation.metadata.model", model),
        _json_attribute("langfuse.observation.input", {"case_characters": case_characters}),
        _json_attribute(
            "langfuse.observation.output",
            {"status": status, "response_characters": response_characters},
        ),
    ]
    if status != "succeeded":
        root_attributes.extend(
            [
                _attribute("langfuse.observation.level", "ERROR"),
                _attribute("langfuse.observation.status_message", status),
            ]
        )
    spans = [
        {
            "traceId": trace_id,
            "spanId": root_id,
            "name": "run-agent",
            "startTimeUnixNano": _nanos(started_at),
            "endTimeUnixNano": _nanos(finished_at),
            "attributes": root_attributes,
        }
    ]
    for step in steps:
        step_id = token_hex(8)
        kind = "generation" if step.kind == "llm" else "tool"
        name = "generate-response" if kind == "generation" else "execute-tool"
        end = step.started_at + timedelta(milliseconds=max(step.duration_ms, 0))
        attributes = [
            *common,
            _attribute("langfuse.observation.type", kind),
            _attribute("langfuse.observation.metadata.run_step", str(step.seq)),
            _json_attribute("langfuse.observation.input", step.input_summary),
            _json_attribute("langfuse.observation.output", step.output_summary),
        ]
        if kind == "generation":
            attributes.extend(
                [
                    _attribute("langfuse.observation.model.name", model),
                    _json_attribute(
                        "langfuse.observation.usage_details",
                        {"input": step.input_tokens or 0, "output": step.output_tokens or 0},
                    ),
                ]
            )
        elif step.tool_name:
            attributes.append(_attribute("langfuse.observation.metadata.tool_name", step.tool_name))
        if step.error:
            attributes.append(_attribute("langfuse.observation.level", "ERROR"))
        spans.append(
            {
                "traceId": trace_id,
                "spanId": step_id,
                "parentSpanId": root_id,
                "name": name,
                "startTimeUnixNano": _nanos(step.started_at),
                "endTimeUnixNano": _nanos(end),
                "attributes": attributes,
            }
        )
    return {
        "resourceSpans": [
            {
                "resource": {"attributes": [_attribute("service.name", "erp-agent-platform")]},
                "scopeSpans": [{"scope": {"name": "erp-agent-platform"}, "spans": spans}],
            }
        ]
    }


async def export(payload: dict, settings: Settings) -> None:
    """Best-effort export; observability must not change a completed run's outcome."""
    if not configured(settings):
        return
    base_url = settings.langfuse_base_url or ""
    parsed = urlsplit(base_url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        logger.warning("Langfuse trace skipped: invalid HTTPS base URL")
        return
    endpoint = f"{base_url.rstrip('/')}/api/public/otel/v1/traces"
    headers = {
        "Authorization": f"Bearer {settings.langfuse_secret_key.get_secret_value()}",
        "langfuse-project-id": settings.langfuse_public_key.get_secret_value(),
        "x-langfuse-ingestion-version": "4",
    }
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            response = await client.post(endpoint, headers=headers, json=payload)
        if response.status_code >= 300:
            logger.warning("Langfuse trace export failed status=%d", response.status_code)
    except Exception as exc:
        logger.warning("Langfuse trace export failed type=%s", type(exc).__name__)
