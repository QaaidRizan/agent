"""Persist chat turns separately from runs; never hold a DB lock over execution."""

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.errors import conflict, not_found
from app.core.logging import redact
from app.core.security import Ctx, require_client
from app.modules.agent_chat.models import AgentChat, AgentChatTurn
from app.modules.agent_chat.schemas import (
    Chat,
    ChatList,
    ChatSummary,
    CreateChat,
    Message,
    PendingChange,
    PostMessage,
    State,
    unsafe_text,
)
from app.modules.agents.models import Agent
from app.modules.runs.models import Run

ACTIVE_LIMIT = 50
TURN_LIMIT = 100
PROPOSAL_TTL = timedelta(minutes=10)
# Longer than the configured five-minute maximum. Never unlock or replay on timeout.
STALE_AFTER = timedelta(minutes=10)
NEW_CHAT = "New chat"
UNKNOWN = "The result is unverified. Check the audit and the ERP before trying any change again."
_DECISION_WORDS = frozenset(
    "yes yeah yep ok okay no nope cancel confirm agreed approve decline sure proceed go ahead "
    "do it apply the change please y n".split()
)


@dataclass(frozen=True)
class ReservedTurn:
    id: UUID
    content: str
    history: list[dict[str, str]]
    approved: dict | None


def _owner(model, agent_id: UUID, ctx: Ctx) -> tuple:
    return (
        model.client_id == require_client(ctx),
        model.agent_id == agent_id,
        model.owner_id == ctx.user_id,
    )


async def _owned(
    db: AsyncSession, ctx: Ctx, agent_id: UUID, chat_id: UUID, *, read: bool = False
) -> AgentChat:
    chat = await db.scalar(
        select(AgentChat)
        .where(AgentChat.id == chat_id, *_owner(AgentChat, agent_id, ctx))
        .with_for_update(read=read)
        .execution_options(populate_existing=True)
    )
    if chat is None:
        raise not_found()
    return chat


async def _turns(db: AsyncSession, ctx: Ctx, chat: AgentChat) -> list[AgentChatTurn]:
    return list(
        await db.scalars(
            select(AgentChatTurn)
            .where(
                AgentChatTurn.chat_id == chat.id,
                *_owner(AgentChatTurn, chat.agent_id, ctx),
            )
            .order_by(AgentChatTurn.seq)
            .execution_options(populate_existing=True)
        )
    )


def _state(chat: AgentChat, turns: list[AgentChatTurn]) -> State:
    if chat.archived_at:
        return "archived"
    if turns:
        last = turns[-1]
        if last.state == "uncertain":
            return "uncertain"
        if last.state == "running":
            return "uncertain" if datetime.now(UTC) - last.created_at >= STALE_AFTER else "running"
        if last.seq >= TURN_LIMIT:
            return "full"
    return "ready"


def _pending(chat: AgentChat) -> PendingChange | None:
    if (
        chat.pending_id
        and chat.pending_payload
        and chat.pending_expires_at
        and chat.pending_expires_at > datetime.now(UTC)
    ):
        return PendingChange(
            id=chat.pending_id,
            description=chat.pending_payload["description"],
            expires_at=chat.pending_expires_at,
        )
    return None


def _clear_pending(chat: AgentChat) -> None:
    chat.pending_id = None
    chat.pending_payload = None
    chat.pending_expires_at = None


def _details(chat: AgentChat, turns: list[AgentChatTurn]) -> Chat:
    messages = []
    for turn in turns:
        messages.append(
            Message(id=turn.id, role="user", content=turn.user_text, created_at=turn.created_at)
        )
        if turn.assistant_id and turn.finished_at and turn.assistant_text:
            messages.append(
                Message(
                    id=turn.assistant_id,
                    role="assistant",
                    content=turn.assistant_text,
                    created_at=turn.finished_at,
                    run_id=turn.run_id,
                )
            )
    state = _state(chat, turns)
    return Chat(
        **ChatSummary.model_validate(chat).model_dump(),
        messages=messages,
        state=state,
        pending_change=_pending(chat) if state == "ready" else None,
    )


async def list_chats(db: AsyncSession, ctx: Ctx, agent_id: UUID) -> ChatList:
    cid = require_client(ctx)
    if not await db.scalar(select(Agent.id).where(Agent.id == agent_id, Agent.client_id == cid)):
        raise not_found()
    rows = await db.scalars(
        select(AgentChat)
        .where(*_owner(AgentChat, agent_id, ctx), AgentChat.archived_at.is_(None))
        .order_by(AgentChat.updated_at.desc(), AgentChat.id.desc())
        .limit(ACTIVE_LIMIT)
    )
    return ChatList(data=[ChatSummary.model_validate(row) for row in rows])


async def create_chat(db: AsyncSession, ctx: Ctx, agent_id: UUID, body: CreateChat) -> Chat:
    cid = require_client(ctx)
    # Serialize the cap check and creation without a new distributed lock.
    agent = await db.scalar(
        select(Agent).where(Agent.client_id == cid, Agent.id == agent_id).with_for_update()
    )
    if not agent:
        raise not_found()
    if not agent.enabled:
        raise conflict("This agent is disabled.")
    count = await db.scalar(
        select(func.count())
        .select_from(AgentChat)
        .where(*_owner(AgentChat, agent_id, ctx), AgentChat.archived_at.is_(None))
    )
    if count is not None and count >= ACTIVE_LIMIT:
        raise conflict("Archive a conversation before creating another one.")
    chat = AgentChat(
        client_id=cid, agent_id=agent_id, owner_id=ctx.user_id, title=body.title or NEW_CHAT
    )
    db.add(chat)
    await db.flush()
    result = _details(chat, [])
    await db.commit()
    return result


async def get_chat(db: AsyncSession, ctx: Ctx, agent_id: UUID, chat_id: UUID) -> Chat:
    chat = await _owned(db, ctx, agent_id, chat_id, read=True)
    return _details(chat, await _turns(db, ctx, chat))


async def archive_chat(db: AsyncSession, ctx: Ctx, agent_id: UUID, chat_id: UUID) -> Chat:
    chat = await _owned(db, ctx, agent_id, chat_id)
    turns = await _turns(db, ctx, chat)
    if _state(chat, turns) == "running":
        raise conflict("Wait for the active turn to finish before archiving.")
    if not chat.archived_at:
        chat.archived_at = chat.updated_at = datetime.now(UTC)
        _clear_pending(chat)
    result = _details(chat, turns)
    await db.commit()
    return result


def _history(turns: list[AgentChatTurn]) -> list[dict[str, str]]:
    pairs = []
    remaining = 16_000
    for turn in reversed(turns[-12:]):
        if not turn.assistant_text:
            break
        remaining -= len(turn.user_text) + len(turn.assistant_text)
        if remaining < 0:
            break
        pairs.append((turn.user_text, turn.assistant_text))
    return [
        {"role": role, "content": text}
        for user, reply in reversed(pairs)
        for role, text in (("user", user), ("assistant", reply))
    ]


async def reserve(
    db: AsyncSession, ctx: Ctx, agent_id: UUID, chat_id: UUID, body: PostMessage
) -> Chat | ReservedTurn:
    chat = await _owned(db, ctx, agent_id, chat_id)
    turns = await _turns(db, ctx, chat)
    fingerprint = hashlib.sha256(body.model_dump_json(exclude_unset=True).encode()).hexdigest()
    previous = next((row for row in turns if row.request_id == body.request_id), None)
    if previous is not None:
        if previous.fingerprint != fingerprint:
            raise conflict("That request ID was already used for a different message.")
        return _details(chat, turns)
    state = _state(chat, turns)
    if state != "ready":
        raise conflict(
            {
                "running": "A turn is already in progress. Refresh to see its result.",
                "uncertain": UNKNOWN,
                "archived": "This chat is archived.",
                "full": "This chat has reached its limit. Start another chat.",
            }[state]
        )
    last = turns[-1].assistant_id if turns else None
    if "last_message_id" in body.model_fields_set and last != body.last_message_id:
        raise conflict("The chat changed in another tab. Refresh before sending.")
    approved = None
    if body.decision:
        proposal = _pending(chat)
        if not proposal or proposal.id != body.proposal_id:
            raise conflict("That proposal is no longer active. Ask for a fresh comparison.")
        if body.decision == "approve":
            approved = chat.pending_payload
            content = "Yes, apply this change."
        else:
            content = "No, cancel this change."
    else:
        assert body.content is not None
        content = body.content
        words = re.findall(r"\w+", content.lower())
        if words and set(words) <= _DECISION_WORDS:
            if _pending(chat):
                raise conflict("Use the buttons on the proposed change to approve or decline it.")
            raise conflict("There is no active proposal. Describe the change you want.")
    _clear_pending(chat)  # One decision or any replacement text invalidates the old proposal.
    now = datetime.now(UTC)
    if not turns and chat.title == NEW_CHAT:
        chat.title = " ".join(content.split())[:72]
    chat.updated_at = now
    turn = AgentChatTurn(
        id=uuid4(),
        client_id=chat.client_id,
        agent_id=agent_id,
        owner_id=ctx.user_id,
        chat_id=chat_id,
        request_id=body.request_id,
        fingerprint=fingerprint,
        seq=len(turns) + 1,
        state="running",
        user_text=content,
        created_at=now,
        decision=body.decision,
        proposal_id=body.proposal_id,
    )
    db.add(turn)
    if body.decision == "decline":
        _reply(turn, "Cancelled. No change was sent.", None, False)
        response = _details(chat, [*turns, turn])
        await db.commit()
        return response
    result = ReservedTurn(turn.id, content, _history(turns), approved)
    # The agent loop also commits. The reservation must survive all of those commits,
    # process crashes and browser retries, even if we never receive the final response.
    await db.commit()
    return result


def _reply(turn: AgentChatTurn, content: str, run_id: UUID | None, uncertain: bool) -> None:
    turn.assistant_id = uuid4()
    turn.assistant_text = content
    turn.run_id = run_id
    turn.finished_at = datetime.now(UTC)
    turn.state = "uncertain" if uncertain else "completed"


def _validated_proposal(payload: dict) -> dict:
    if not isinstance(payload, dict) or redact(payload) != payload:
        raise ValueError("Invalid proposal")
    description = payload.get("description")
    encoded = json.dumps(payload, allow_nan=False, ensure_ascii=False)
    if (
        not isinstance(description, str)
        or not 1 <= len(description.strip()) <= 1000
        or len(description) > 1000
        or unsafe_text(encoded)
        or len(encoded.encode()) > 16_384
    ):
        raise ValueError("Invalid proposal")
    return payload


async def finish(
    db: AsyncSession, ctx: Ctx, agent_id: UUID, chat_id: UUID, turn_id: UUID, result: dict
) -> Chat:
    chat = await _owned(db, ctx, agent_id, chat_id)
    turns = await _turns(db, ctx, chat)
    turn = turns[-1]
    if turn.id != turn_id or turn.state != "running":
        # e.g. loss of commit acknowledgement; never execute or append another reply.
        return _details(chat, turns)
    content = result["content"]
    if not isinstance(content, str) or not content.strip() or unsafe_text(content):
        raise ValueError("Unsafe chat result")
    run_id = UUID(str(result["run_id"])) if result.get("run_id") else None
    if run_id and not await db.scalar(
        select(Run.id).where(
            Run.id == run_id,
            Run.triggered_by == ctx.user_id,
            Run.agent_id == agent_id,
            Run.client_id == chat.client_id,
        )
    ):
        raise ValueError("Invalid chat run")
    uncertain = bool(result.get("uncertain"))
    now = datetime.now(UTC)
    if result.get("proposal") is not None and not uncertain and not chat.archived_at:
        if turn.seq < TURN_LIMIT:
            chat.pending_payload = _validated_proposal(result["proposal"])
            chat.pending_expires_at = now + PROPOSAL_TTL
            chat.pending_id = uuid4()
        else:
            content = "This chat is full. Start a new chat to request a fresh comparison."
    _reply(turn, content.strip()[:4000], run_id, uncertain)
    chat.updated_at = now
    response = _details(chat, turns)
    await db.commit()
    return response
