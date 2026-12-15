"""Opt-in private chat API. Keep ordinary Run Investigation behavior unchanged."""

import asyncio
import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import require_role
from app.core.security import Ctx
from app.db.session import get_db
from app.modules.agent_chat import service
from app.modules.agent_chat.execution import execute_chat_turn
from app.modules.agent_chat.schemas import Chat, ChatList, CreateChat, PostMessage

router = APIRouter(prefix="/agents/{agent_id}/chats", tags=["agent chat"])
logger = logging.getLogger(__name__)
Builder = Annotated[Ctx, Depends(require_role("builder"))]
Session = Annotated[AsyncSession, Depends(get_db)]


@router.get("")
async def list_chats(agent_id: UUID, db: Session, ctx: Builder) -> ChatList:
    return await service.list_chats(db, ctx, agent_id)


@router.post("", status_code=201)
async def create_chat(agent_id: UUID, body: CreateChat, db: Session, ctx: Builder) -> Chat:
    return await service.create_chat(db, ctx, agent_id, body)


@router.get("/{chat_id}")
async def get_chat(agent_id: UUID, chat_id: UUID, db: Session, ctx: Builder) -> Chat:
    return await service.get_chat(db, ctx, agent_id, chat_id)


@router.post("/{chat_id}/archive")
async def archive_chat(agent_id: UUID, chat_id: UUID, db: Session, ctx: Builder) -> Chat:
    return await service.archive_chat(db, ctx, agent_id, chat_id)


@router.post("/{chat_id}/messages")
async def send_message(
    agent_id: UUID, chat_id: UUID, body: PostMessage, db: Session, ctx: Builder
) -> Chat:
    turn = await service.reserve(db, ctx, agent_id, chat_id, body)
    if isinstance(turn, Chat):
        return turn  # Existing request or local cancellation, not a new run.
    try:
        # Hard outer bound, in addition to the agent's own shorter execution timeout.
        async with asyncio.timeout(330):
            result = await execute_chat_turn(
                db, ctx, agent_id, turn.content, turn.history, approved=turn.approved
            )
        return await service.finish(db, ctx, agent_id, chat_id, turn.id, result)
    except Exception as exc:
        # Never log provider payloads, DB parameters, prompts or ERP responses.
        logger.warning("Chat turn unavailable type=%s", type(exc).__name__)
        await db.rollback()
        fallback = {"content": service.UNKNOWN, "uncertain": True}
        if isinstance(exc, HTTPException) and turn.approved is None:
            # Execution only raises these before attempting a write; after a possible
            # write an exception must be treated as unverified, not automatically retried.
            if exc.status_code in (400, 403, 404, 409, 429):
                message = (
                    "The run limit was reached. Wait a minute before starting another turn."
                    if exc.status_code == 429
                    else "The agent could not start. Check access, tools and configuration."
                )
                fallback = {"content": message}
        return await service.finish(db, ctx, agent_id, chat_id, turn.id, fallback)
