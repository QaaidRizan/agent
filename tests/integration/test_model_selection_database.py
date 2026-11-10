"""Opt-in PostgreSQL coverage; outer transaction rolls back all synthetic records."""

import os
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from app.core.model_catalog import DEFAULT_MODEL, ModelId, Provider
from app.core.security import Ctx
from app.db.audit import AuditEvent
from app.db.session import SessionLocal
from app.modules.agents import model_selection, service
from app.modules.agents.models import Agent, ModelSelection
from app.modules.agents.schemas import CreateAgent, ModelSelectionRequest, UpdateAgent
from app.modules.clients.models import Client
from app.modules.runs.models import Run
from app.modules.runs.service import create_run

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_MODEL_DB_TESTS") != "1", reason="Requires migrated PostgreSQL database"
)


@pytest.fixture
async def db():
    engine = SessionLocal.kw["bind"]
    async with engine.connect() as connection:
        outer = await connection.begin()
        try:
            async with SessionLocal(
                bind=connection, join_transaction_mode="create_savepoint"
            ) as session:
                yield session
        finally:
            await outer.rollback()


async def test_selection_lifecycle_atomicity_tenant_guards_and_run_snapshot(db):
    tenant, other = Client(name=f"Model test {uuid4()}"), Client(name=f"Other model test {uuid4()}")
    db.add_all([tenant, other])
    await db.flush()
    cid, other_cid = tenant.id, other.id
    await db.commit()
    ctx = Ctx(uuid4(), cid, "builder", False, ())
    created = await service.create_agent(CreateAgent(name="Model agent"), db, ctx)
    aid, sid = created["id"], created["model_selection_id"]
    assert created["provider"] == "gemini"
    choice = await service.get_model_selection(aid, db, ctx)
    assert choice["model"] == DEFAULT_MODEL
    assert choice["created_by"] == ctx.user_id
    assert choice["client_id"] == cid
    assert await model_selection.find_selection(db, other_cid, aid) is None
    for operation in (
        service.get_model_selection(aid, db, Ctx(uuid4(), other_cid, "builder", False, ())),
        service.update_agent(
            aid, UpdateAgent(name="forbidden"), db, Ctx(uuid4(), other_cid, "builder", False, ())
        ),
    ):
        with pytest.raises(HTTPException) as error:
            await operation
        assert error.value.status_code == 404

    run = await create_run(
        db,
        client_id=cid,
        agent_id=aid,
        triggered_by=ctx.user_id,
        input="Synthetic check",
        context={},
        model=DEFAULT_MODEL,
        provider=Provider.GEMINI,
        model_selection_id=sid,
        system_prompt_snapshot="test",
        status="succeeded",
    )
    run_id = run.id
    changed = await service.set_model_selection(
        aid, ModelSelectionRequest(provider=Provider.OPENAI, model=ModelId.GPT_61_SOL), db, ctx
    )
    assert changed["id"] == sid
    assert changed["created_at"] == choice["created_at"]
    assert changed["updated_at"] >= choice["updated_at"]
    assert (await service.get_agent(aid, db, ctx))["model"] == ModelId.GPT_61_SOL
    await db.refresh(run)
    assert (run.provider, run.model, run.model_selection_id) == (
        Provider.GEMINI,
        DEFAULT_MODEL,
        sid,
    )
    assert (await db.scalar(select(Run).where(Run.id == run_id))).model == DEFAULT_MODEL

    # Updating model alone infers its provider and changes the current choice in place.
    patched = await service.update_agent(aid, UpdateAgent(model=DEFAULT_MODEL), db, ctx)
    assert patched["provider"] == "gemini" and patched["model_selection_id"] == sid

    await service.create_agent(CreateAgent(name="Taken name"), db, ctx)
    with pytest.raises(HTTPException) as conflict:
        await service.update_agent(
            aid,
            UpdateAgent(name="Taken name", provider=Provider.OPENAI, model=ModelId.GPT_61_SOL),
            db,
            ctx,
        )
    assert conflict.value.status_code == 409
    current = await service.get_agent(aid, db, ctx)
    assert current["name"] == "Model agent"
    assert current["model"] == DEFAULT_MODEL and current["provider"] == "gemini"
    assert (
        await db.scalar(
            select(func.count()).select_from(ModelSelection).where(ModelSelection.agent_id == aid)
        )
        == 1
    )
    audit = await db.scalar(
        select(AuditEvent).where(
            AuditEvent.resource_type == "model_selections", AuditEvent.resource_id == str(sid)
        )
    )
    assert audit is not None and audit.client_id == cid

    # Even direct SQL cannot attach a selection to a foreign tenant's agent.
    bare = Agent(client_id=cid, name="Bare test", model=DEFAULT_MODEL)
    db.add(bare)
    await db.flush()
    bare_id = bare.id
    with pytest.raises(IntegrityError):
        async with db.begin_nested():
            await db.execute(
                text("""
                insert into app.model_selections (client_id, agent_id, provider, model)
                values (:cid, :aid, 'gemini', :model)
            """),
                {"cid": other_cid, "aid": bare_id, "model": DEFAULT_MODEL},
            )
    with pytest.raises(IntegrityError):
        async with db.begin_nested():
            await db.execute(
                text("""
                insert into app.runs (client_id, agent_id, triggered_by, input, model,
                                      system_prompt_snapshot, model_selection_id)
                values (:cid, :aid, :uid, 'test', :model, 'test', :sid)
            """),
                {
                    "cid": cid,
                    "aid": bare_id,
                    "uid": ctx.user_id,
                    "model": DEFAULT_MODEL,
                    "sid": sid,
                },
            )


async def test_selection_table_rls_and_no_direct_client_access(db):
    assert await db.scalar(
        text("select relrowsecurity from pg_class where oid='app.model_selections'::regclass")
    )
    for role in ("anon", "authenticated"):
        assert not await db.scalar(
            text("select has_table_privilege(:role, 'app.model_selections', 'SELECT')"),
            {"role": role},
        )
