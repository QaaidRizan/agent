import asyncio
import json
import logging
import time
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.integrations import langfuse
from app.integrations.llm import ModelConfig, ProviderError, generate
from app.modules.agents.formater import format_response
from app.modules.agents.models import Agent
from app.modules.connections.service import find_owned
from app.modules.runs import service as run_service
from app.modules.runs.models import Run, RunStep
from app.modules.tools.http_executor import execute_tool
from app.modules.tools.models import Tool
from app.runtime.assemble_prompt import assemble_prompt
from app.runtime.prompts.platform_rules import PLATFORM_RULES

logger = logging.getLogger(__name__)


def log_run_timing(run_id: UUID | str, phase: str, duration_ms: int) -> None:
    logger.info(
        "agent_run_timing run_id=%s phase=%s duration_ms=%d",
        run_id,
        phase,
        duration_ms,
    )


async def export_run_trace(db: AsyncSession, row: Run, agent_id: UUID, user_id: UUID) -> None:
    """Export safe run summaries after persistence, without affecting the run result."""
    settings = get_settings()
    if not langfuse.configured(settings):
        return
    try:
        query = select(RunStep).where(RunStep.run_id == row.id).order_by(RunStep.seq)
        steps = list((await db.scalars(query)).all())
        trace_steps = []
        for step in steps:
            step_input = step.input or {}
            step_output = step.output or {}
            duration = max(step.duration_ms or 0, 0)
            if step.type == "llm":
                input_summary = {
                    "message_count": step_input.get("messageCount", 0),
                    "available_tools": step_input.get("toolNames", []),
                }
                output_summary = {
                    "stop_reason": step_output.get("stopReason"),
                    "called_tools": [
                        call.get("name")
                        for call in step_output.get("toolCalls", [])
                        if isinstance(call, dict)
                    ],
                    "response_characters": len(step_output.get("text") or ""),
                }
            else:
                input_summary = {"argument_count": len(step_input)}
                output_summary = {
                    "result_fields": len(step_output),
                    "truncated": step.output_truncated,
                    "error": bool(step.error),
                }
            trace_steps.append(
                langfuse.TraceStep(
                    seq=step.seq,
                    kind=step.type,
                    started_at=step.created_at - timedelta(milliseconds=duration),
                    duration_ms=duration,
                    input_summary=input_summary,
                    output_summary=output_summary,
                    tool_name=step.tool_name,
                    input_tokens=step.input_tokens,
                    output_tokens=step.output_tokens,
                    error=bool(step.error),
                )
            )
        payload = langfuse.build_payload(
            run_id=row.id,
            agent_id=agent_id,
            client_id=row.client_id,
            user_id=user_id,
            provider=row.provider or "unknown",
            model=row.model,
            status=row.status,
            started_at=row.started_at,
            finished_at=row.finished_at or datetime.now(UTC),
            case_characters=len(row.input),
            response_characters=len(row.output or ""),
            steps=trace_steps,
            environment=settings.langfuse_environment,
        )
        await langfuse.export(payload, settings)
    except Exception as exc:
        logger.warning("Langfuse trace assembly failed type=%s", type(exc).__name__)


async def run_agent(
    db: AsyncSession,
    agent: Agent,
    tools: list[Tool],
    client_id: UUID,
    user_id: UUID,
    user_input: str,
    context: dict | None,
    model_config: ModelConfig,
) -> Run:
    # Keep the scalar identity before any commit/rollback can expire the ORM object.
    agent_id = agent.id
    case = json.dumps({"context": context or {}, "date": datetime.now(UTC).date().isoformat()})
    prompt = assemble_prompt(PLATFORM_RULES, agent.internal_prompt, agent.external_prompt, case)
    phase_started = time.monotonic()
    row = await run_service.create_run(
        db,
        client_id=client_id,
        agent_id=agent_id,
        triggered_by=user_id,
        input=user_input,
        context=context or {},
        model=model_config.model,
        provider=model_config.provider,
        model_selection_id=model_config.selection_id,
        system_prompt_snapshot=prompt,
        status="running",
    )
    run_id = row.id
    log_run_timing(run_id, "create_run_persist", int((time.monotonic() - phase_started) * 1000))
    messages = [{"role": "user", "content": user_input}]
    tool_by_name = {tool.name: tool for tool in tools if tool.enabled}
    definitions = [
        {
            "name": t.name,
            "description": (
                f"{t.description} Configured ERP operation: {t.method or 'GET'} {t.url_template}."
            ),
            "input_schema": t.input_schema,
        }
        for t in tool_by_name.values()
    ]
    seq = 0
    provider_started = 0.0
    provider_duration_ms = 0

    async def audit_request(url: str, payload: dict) -> None:
        nonlocal seq, provider_started
        seq += 1
        phase_started = time.monotonic()
        await run_service.record_agent_audit(
            db,
            client_id=client_id,
            agent_id=agent_id,
            run_id=row.id,
            seq=seq,
            event_type="llm_request",
            loop_no=current_loop,
            provider=model_config.provider,
            model=model_config.model,
            method="POST",
            url=url,
            request_payload=payload,
        )
        log_run_timing(
            run_id, "llm_request_audit_persist", int((time.monotonic() - phase_started) * 1000)
        )
        provider_started = time.monotonic()

    async def audit_response(status_code: int, payload: object) -> None:
        nonlocal seq, provider_duration_ms
        seq += 1
        provider_ms = int((time.monotonic() - provider_started) * 1000)
        provider_duration_ms = provider_ms
        log_run_timing(run_id, "llm_provider_call", provider_ms)
        phase_started = time.monotonic()
        await run_service.record_agent_audit(
            db,
            client_id=client_id,
            agent_id=agent_id,
            run_id=row.id,
            seq=seq,
            event_type="llm_response",
            loop_no=current_loop,
            provider=model_config.provider,
            model=model_config.model,
            status_code=status_code,
            response_payload=payload,
            duration_ms=provider_ms,
        )
        log_run_timing(
            run_id, "llm_response_audit_persist", int((time.monotonic() - phase_started) * 1000)
        )

    current_loop = 0
    try:
        async with asyncio.timeout(agent.timeout_seconds):
            for loop_no in range(1, agent.max_steps + 1):
                current_loop = loop_no
                provider_duration_ms = 0
                answer = await generate(
                    model_config,
                    prompt,
                    messages,
                    definitions,
                    on_request=audit_request,
                    on_response=audit_response,
                )
                blocks = answer.get("content", [])
                calls = [x for x in blocks if x.get("type") == "tool_use"]
                text = "\n".join(x.get("text", "") for x in blocks if x.get("type") == "text")
                usage = answer.get("usage", {})
                row.total_input_tokens += usage.get("input_tokens", 0)
                row.total_output_tokens += usage.get("output_tokens", 0)
                seq += 1
                output = {
                    "text": text,
                    "toolCalls": [
                        {"id": x["id"], "name": x["name"], "arguments": x.get("input", {})}
                        for x in calls
                    ],
                    "stopReason": answer.get("stop_reason"),
                }
                phase_started = time.monotonic()
                await run_service.record_step(
                    db,
                    run_id=row.id,
                    seq=seq,
                    loop_no=loop_no,
                    type="llm",
                    input={"messageCount": len(messages), "toolNames": list(tool_by_name)},
                    output=output,
                    duration_ms=provider_duration_ms,
                    input_tokens=usage.get("input_tokens"),
                    output_tokens=usage.get("output_tokens"),
                )
                log_run_timing(
                    run_id, "llm_step_persist", int((time.monotonic() - phase_started) * 1000)
                )
                if answer.get("stop_reason") not in {"end_turn", "tool_use", "stop_sequence"}:
                    row.status = "failed"
                    row.error = (
                        "LLM response reached token limit"
                        if answer.get("stop_reason") == "max_tokens"
                        else "LLM response was blocked or incomplete"
                    )
                    break
                if not calls:
                    if not text.strip():
                        row.status = "failed"
                        row.error = "LLM returned no usable text or tool calls"
                        break
                    row.output = format_response(text).content
                    row.status = "succeeded"
                    break
                messages.append(
                    {
                        "role": "assistant",
                        "content": blocks,
                        "provider_content": answer.get("provider_content"),
                    }
                )
                results = []
                for call in calls:
                    tool_duration_ms = 0
                    tool = tool_by_name.get(call.get("name"))
                    arguments = call.get("input", {})
                    seq += 1
                    phase_started = time.monotonic()
                    await run_service.record_agent_audit(
                        db,
                        client_id=client_id,
                        agent_id=agent_id,
                        run_id=row.id,
                        seq=seq,
                        event_type="tool_call",
                        loop_no=loop_no,
                        provider=model_config.provider,
                        model=model_config.model,
                        tool_id=tool.id if tool else None,
                        tool_name=call.get("name"),
                        request_payload={
                            "call_id": call.get("id"),
                            "arguments": arguments,
                            "definition": (
                                {
                                    "description": tool.description,
                                    "input_schema": tool.input_schema,
                                    "scope": tool.scope,
                                    "handler_key": tool.handler_key,
                                    "method": tool.method or "GET",
                                    "url_template": tool.url_template,
                                }
                                if tool
                                else None
                            ),
                        },
                    )
                    log_run_timing(
                        run_id,
                        "tool_call_audit_persist",
                        int((time.monotonic() - phase_started) * 1000),
                    )
                    execution_error = None
                    try:
                        if tool is None:
                            value = {"error": "tool_not_allowed"}
                        else:
                            phase_started = time.monotonic()
                            connection = (
                                await find_owned(db, client_id, tool.connection_id)
                                if tool.connection_id
                                else None
                            )
                            if tool.connection_id:
                                log_run_timing(
                                    run_id,
                                    "connection_lookup",
                                    int((time.monotonic() - phase_started) * 1000),
                                )
                            phase_started = time.monotonic()
                            try:
                                value = await execute_tool(tool, arguments, connection)
                            finally:
                                tool_duration_ms = int((time.monotonic() - phase_started) * 1000)
                                log_run_timing(
                                    run_id,
                                    "tool_execute",
                                    tool_duration_ms,
                                )
                    except Exception:
                        execution_error = "tool_execution_failed"
                        value = {"error": execution_error}
                    seq += 1
                    await run_service.record_agent_audit(
                        db,
                        client_id=client_id,
                        agent_id=agent_id,
                        run_id=row.id,
                        seq=seq,
                        event_type="tool_result",
                        loop_no=loop_no,
                        provider=model_config.provider,
                        model=model_config.model,
                        tool_id=tool.id if tool else None,
                        tool_name=call.get("name"),
                        response_payload=value,
                        error=value.get("error") if isinstance(value, dict) else None,
                        duration_ms=tool_duration_ms,
                        commit=False,
                    )
                    if execution_error:
                        raise RuntimeError(execution_error)
                    output = value
                    phase_started = time.monotonic()
                    await run_service.record_step(
                        db,
                        run_id=row.id,
                        seq=seq,
                        loop_no=loop_no,
                        type="tool",
                        tool_name=call.get("name"),
                        input=arguments,
                        output=output,
                        error=value.get("error") if isinstance(value, dict) else None,
                        duration_ms=tool_duration_ms,
                    )
                    log_run_timing(
                        run_id,
                        "tool_result_and_step_persist",
                        int((time.monotonic() - phase_started) * 1000),
                    )
                    results.append(
                        {
                            "type": "tool_result",
                            "tool_use_id": call["id"],
                            "content": json.dumps(value, default=str),
                            "is_error": isinstance(value, dict) and "error" in value,
                        }
                    )
                messages.append({"role": "user", "content": results})
            else:
                row.status = "max_steps"
                row.output = "Stopped after reaching the maximum number of steps."
    except TimeoutError:
        # The deadline can interrupt a database commit as well as a provider call.
        # Roll back the interrupted transaction before persisting the terminal state.
        await db.rollback()
        row = await db.get(Run, run_id)
        if row is None:
            raise
        row.status = "timeout"
        row.error = "Run timed out"
    except ProviderError as exc:
        row.status = "failed"
        row.error = f"{exc.code}: {exc.message}"
    except Exception:
        await db.rollback()
        row = await db.get(Run, run_id)
        if row is None:
            raise
        row.status = "failed"
        row.error = "Run failed"
    seq += 1
    phase_started = time.monotonic()
    await run_service.record_agent_audit(
        db,
        client_id=client_id,
        agent_id=agent_id,
        run_id=row.id,
        seq=seq,
        event_type="run_finished",
        provider=model_config.provider,
        model=model_config.model,
        response_payload={"status": row.status, "output": row.output},
        error=row.error,
        commit=False,
    )
    result = await run_service.finish_run(db, row)
    log_run_timing(run_id, "finish_run_persist", int((time.monotonic() - phase_started) * 1000))
    await export_run_trace(db, result, agent_id, user_id)
    return result
