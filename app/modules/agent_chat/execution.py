"""Chat-only execution. No change to the one-shot Investigation API.

A database reservation consumes the exact decision before this function runs.
A separately reserved, exact /change command can apply one unambiguous scalar
edit. No provider can supply executable PUT arguments or interpret an approval.
"""

import asyncio
import re
from uuid import UUID

from jsonschema import Draft202012Validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.errors import api_error
from app.core.config import get_settings
from app.core.security import Ctx, require_client
from app.integrations.llm import ProviderError
from app.modules.agent_chat import purchase_order as po
from app.modules.agent_chat.schemas import unsafe_text
from app.modules.agents.model_selection import execution_config
from app.modules.agents.models import Agent, AgentTool
from app.modules.agents.service import run_preflight
from app.modules.clients.models import Client
from app.modules.connections.models import Connection
from app.modules.connections.service import find_owned
from app.modules.runs import service as runs
from app.modules.runs.models import Run
from app.modules.tools.models import Tool
from app.runtime.chat import Trace, converse

_UNVERIFIED = (
    "I couldn't verify the update. Check the order and its audit history in the test ERP "
    "before doing anything else. I didn't retry it."
)
_STALE = (
    "The order or tool configuration changed. No update was sent. "
    "Please restate the change so I can check it again."
)


def _readable(tool: Tool, client_id: UUID) -> bool:
    if not tool.enabled or tool.type != "read" or tool.name == po.PREVIEW:
        return False
    if tool.scope == "internal":
        return (
            not tool.client_id
            and not tool.connection_id
            and tool.method is None
            and tool.handler_key in {"compare_invoice_to_po", "recalculate_invoice_total"}
        )
    return (
        tool.scope == "client"
        and tool.client_id == client_id
        and bool(tool.connection_id)
        and tool.method in (None, "GET")
        and not tool.handler_key
    )


async def _scope(db: AsyncSession, ctx: Ctx, agent: Agent, tools: list[Tool]):
    settings = get_settings()
    if (
        not (settings.agent_chat_sandbox_writes or settings.agent_chat_sandbox_date_patch)
        or settings.auth_enabled
        or agent.id != po.AGENT
        or ctx.client_id != po.CLIENT
        or not any(t.id in {po.WRITE, po.DATE_WRITE} for t in tools)
    ):
        return None
    connection = await find_owned(db, require_client(ctx), po.CONNECTION)
    return po.sandbox(settings, ctx, agent, tools, connection)


async def _still_enabled(db: AsyncSession, ctx: Ctx, expected: po.Sandbox) -> bool:
    # Recheck current attachment and destination after the fresh ERP read, not
    # just the ORM identity map from before it. Do not run rate limiting twice.
    query = (
        select(Agent, Tool, Connection)
        .select_from(Agent)
        .join(Client, Agent.client_id == Client.id)
        .join(AgentTool, Agent.id == AgentTool.agent_id)
        .join(Tool, AgentTool.tool_id == Tool.id)
        .join(Connection, Tool.connection_id == Connection.id)
        .where(
            Agent.id == po.AGENT,
            Agent.client_id == require_client(ctx),
            Client.enabled.is_(True),
            Tool.client_id == ctx.client_id,
            Tool.id.in_([po.READ, po.WRITE, po.DATE_WRITE]),
            Connection.id == po.CONNECTION,
            Connection.client_id == ctx.client_id,
        )
        .execution_options(populate_existing=True)
    )
    rows = (await db.execute(query)).all()
    if len(rows) < 2:
        return False
    scope = po.sandbox(get_settings(), ctx, rows[0][0], [r[1] for r in rows], rows[0][2])
    return bool(scope and scope.fingerprint == expected.fingerprint)


async def _lookup(trace: Trace, scope: po.Sandbox, order_id: str):
    args = {"purchase_order_id": order_id}
    if not Draft202012Validator(scope.lookup.input_schema).is_valid(args):
        raise po.CannotPreview("The lookup tool needs a different input. Check the saved tool.")
    return await trace.tool(scope.lookup, args, scope.connection)


async def _apply(trace: Trace, ctx: Ctx, scope: po.Sandbox | None, approved: dict) -> dict:
    if not scope or approved.get("scope") != scope.fingerprint:
        return {"content": _STALE}
    intent = approved.get("intent")
    if not isinstance(intent, dict) or not re.fullmatch(
        po.ID, str(intent.get("purchase_order_id"))
    ):
        return {"content": _STALE}
    po.validate_intent(intent)
    before = await _lookup(trace, scope, intent["purchase_order_id"])
    rebuilt, args = po.prepare(scope, before, intent)
    if rebuilt != approved:
        return {"content": _STALE}
    return await _deliver(trace, ctx, scope, before, args, intent)


async def _deliver(trace, ctx, scope, before, args, intent):
    if not await _still_enabled(trace.db, ctx, scope):
        return {"content": _STALE}
    order_id = intent["purchase_order_id"]
    # Never substitute provider-supplied arguments, repeat a PUT, or claim the
    # requested value on HTTP success alone. Even a lost response may have applied.
    trace.loop = 2
    result = await trace.tool(scope.update, args, scope.connection, approved=True)
    trace.loop = 3
    after = await _lookup(trace, scope, order_id)
    if po.verified(before, after, args):
        field = intent["field"].replace("_", " ")
        return {
            "content": (
                f"Verified in the test ERP: order {order_id}, {field} is now {intent['target']}."
            )
        }
    if (
        isinstance(result, dict)
        and result.get("error") == "erp_error"
        and result.get("status_code") in {400, 401, 403, 404, 409, 422}
        and after == before
    ):
        return {
            "content": "The test ERP rejected this update. I verified the order is unchanged.",
            "failed": True,
        }
    return {"content": _UNVERIFIED, "uncertain": True}


async def _turn(trace, ctx, agent, tools, config, content, history, approved) -> dict:
    scope = await _scope(trace.db, ctx, agent, tools)
    if approved is not None:
        if agent.max_steps < 3:
            return {"content": "This agent needs three steps to check, apply and verify a change."}
        return await _apply(trace, ctx, scope, approved)

    if content.startswith("/change"):
        if not scope or agent.max_steps < 3:
            return {"content": "This chat can't apply the command. No ERP update was sent."}
        intent = po.direct_command(content)
        before = await _lookup(trace, scope, intent["purchase_order_id"])
        proposal, args = po.prepare(scope, before, intent)
        if unsafe_text(proposal["description"]):
            return {"content": "The change could not be displayed safely. No update was sent."}
        if scope.update.method == "PUT" and po.exact_and_unlinked(before, intent):
            return await _deliver(trace, ctx, scope, before, args, intent)
        return {"content": proposal["description"], "proposal": proposal}

    cid = require_client(ctx)
    reads = {tool.name: tool for tool in tools if _readable(tool, cid)}

    async def read(tool, args):
        if not isinstance(args, dict) or set(args) - tool.input_schema["properties"].keys():
            return {"error": "invalid_arguments"}
        conn = None
        if tool.connection_id:
            conn = await find_owned(trace.db, cid, tool.connection_id)
            if (
                not conn
                or not conn.enabled
                or conn.client_id != cid
                or conn.id != tool.connection_id
            ):
                return {"error": "connection_unavailable"}
        return await trace.tool(tool, args, conn)

    async def preview(args):
        if not scope:
            return {"content": "This chat is read-only. No update was sent."}
        requests = [entry["content"] for entry in history[-24:] if entry["role"] == "user"]
        intent = po.grounded_intent(args, [*requests, content])
        before = await _lookup(trace, scope, intent["purchase_order_id"])
        proposal, _ = po.prepare(scope, before, intent)
        if unsafe_text(proposal["description"]):
            return {"content": "The change could not be displayed safely. No update was sent."}
        return {"content": proposal["description"], "proposal": proposal}

    if re.fullmatch(
        r"(?i)\s*(?:yes|no|ok(?:ay)?|approve|apply|confirm|cancel|do it)[.!?\s]*", content
    ):
        return {"content": "No change was applied. Use the approval buttons on an active proposal."}
    preview_tool = po.PREVIEW_TOOL
    if scope and scope.update.method == "PATCH":
        preview_tool = {
            **preview_tool,
            "description": "Preview a change to a draft purchase order's order date. Never writes. "
            "Use the exact user-supplied order UUID and dates (YYYY-MM-DD). "
            "Supply current only if the user provided an old date.",
            "input_schema": {
                **preview_tool["input_schema"],
                "properties": {
                    **{
                        k: v
                        for k, v in preview_tool["input_schema"]["properties"].items()
                        if k != "line_id"
                    },
                    "field": {"type": "string", "enum": ["order_date"]},
                },
            },
        }
    return await converse(
        trace,
        agent,
        config,
        content,
        history,
        reads,
        read,
        preview_tool if scope and agent.max_steps >= 3 else None,
        preview,
        lambda text: not unsafe_text(text),
    )


async def execute_chat_turn(db, ctx, agent_id, content, history, approved=None):
    """Called only after service-side ownership checks and one committed reservation."""
    cid = require_client(ctx)
    if not get_settings().agent_chat_enabled or (
        not ctx.platform_admin and ctx.role not in {"admin", "builder"}
    ):
        raise api_error(403, "chat_unavailable", "Chat unavailable")
    agent, tools = await runs.prepare_run(agent_id, db, ctx)
    check = await run_preflight(agent_id, db, ctx)
    if not check.ready:
        raise api_error(409, "chat_setup_incomplete", "Check the saved agent configuration")
    config = await execution_config(db, cid, agent_id)
    row = await runs.create_run(
        db,
        client_id=cid,
        agent_id=agent_id,
        triggered_by=ctx.user_id,
        input="Private chat turn",
        context={},
        model=config.model,
        provider=config.provider,
        model_selection_id=config.selection_id,
        system_prompt_snapshot="[private chat]",
        status="running",
    )
    trace = Trace(db, row)
    status = "succeeded"
    error = None
    try:
        async with asyncio.timeout(agent.timeout_seconds):
            result = await _turn(trace, ctx, agent, tools, config, content, history, approved)
        if result.pop("max_steps", False):
            status, error = "max_steps", "Chat step limit reached"
        if result.pop("failed", False):
            status, error = "failed", "ERP rejected the requested change"
    except po.CannotPreview as exc:
        result = {"content": str(exc)}
    except ProviderError:
        status, error = "failed", "Model request failed"
        result = {"content": "The model request failed. No ERP updates were sent."}
    except Exception as exc:
        await db.rollback()
        trace.row = await db.get(Run, trace.run_id)
        status = "timeout" if isinstance(exc, TimeoutError) else "failed"
        error = "Chat turn timed out" if status == "timeout" else "Chat turn failed"
        result = {"content": f"{error}. No ERP updates were sent."}
        if trace.sent:
            result = {"content": _UNVERIFIED, "uncertain": True}
    if result.get("uncertain"):
        status, error = "failed", "Update could not be verified"
    await trace.finish(status, error)
    return {**result, "run_id": trace.run_id}
