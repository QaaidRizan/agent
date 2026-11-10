"""Opt-in PostgreSQL tests. All synthetic business/audit rows are rolled back."""

import os
from uuid import uuid4

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError

from app.core.audit import AuditContext, current_audit, identify_actor
from app.core.security import Ctx
from app.db.audit import AuditEvent
from app.db.session import SessionLocal
from app.modules.audit import service
from app.modules.clients.models import Client

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_AUDIT_DB_TESTS") != "1", reason="Requires migrated PostgreSQL database"
)


@pytest.fixture
async def audit_db():
    context = AuditContext(
        uuid4(), "PATCH", "/api/v1/connections/{connection_id}", "test", "development"
    )
    token = current_audit.set(context)
    try:
        async with SessionLocal() as db:
            try:
                yield db, context
            finally:
                await db.rollback()
    finally:
        current_audit.reset(token)


async def test_atomic_changes_attribution_redaction_and_history_reads(audit_db):
    db, context = audit_db
    # Start a transaction before identity resolution, as get_ctx does in real requests.
    await db.execute(text("select 1"))
    uid = uuid4()
    identify_actor(uid, "development")
    client = Client(name=f"Audit test {uuid4()}")
    db.add(client)
    await db.flush()
    context.client_id = client.id
    creation = await db.scalar(
        select(AuditEvent).where(
            AuditEvent.request_id == context.request_id, AuditEvent.resource_type == "clients"
        )
    )
    assert creation.actor_user_id == uid
    assert creation.client_id == client.id
    assert creation.before_values is None
    assert creation.after_values["name"] == client.name

    conn_id = uuid4()
    await db.execute(
        text("""
        insert into app.connections (id, client_id, name, base_url, auth_type, encrypted_secret)
        values (:id, :client_id, 'Audit ERP', 'https://erp.example.com', 'bearer', 'cipher-secret')
    """),
        {"id": conn_id, "client_id": client.id},
    )
    await db.execute(
        text("""
        update app.connections set name='Renamed ERP', encrypted_secret='rotated-secret'
        where id=:id
    """),
        {"id": conn_id},
    )
    rows = list(
        (
            await db.scalars(
                select(AuditEvent)
                .where(
                    AuditEvent.resource_type == "connections",
                    AuditEvent.resource_id == str(conn_id),
                )
                .order_by(AuditEvent.id)
            )
        ).all()
    )
    assert [row.action for row in rows] == ["insert", "update"]
    assert rows[1].before_values["name"] == "Audit ERP"
    assert rows[1].after_values["name"] == "Renamed ERP"
    assert "encrypted_secret" in rows[1].changed_fields
    assert rows[1].before_values["encrypted_secret"] == "[REDACTED]"
    assert "cipher-secret" not in str(rows[0].after_values)
    assert "rotated-secret" not in str(rows[1].after_values)

    # Other tenant's event exists but cannot be retrieved through a tenant admin query.
    foreign_client = Client(name=f"Other audit test {uuid4()}")
    db.add(foreign_client)
    await db.flush()
    ctx = Ctx(uid, client.id, "admin", False, ())
    result = await service.list_events(
        db=db,
        ctx=ctx,
        scope="tenant",
        limit=1,
        cursor=None,
        request_id=context.request_id,
        actor_user_id=None,
        event_type=None,
        resource_type=None,
        resource_id=None,
        method=None,
        status_code=None,
        from_=None,
        to=None,
    )
    assert result["next_cursor"]
    assert all(row["client_id"] == client.id for row in result["data"])
    detail = await service.get_event(int(result["data"][0]["id"]), db=db, ctx=ctx, scope="tenant")
    assert detail["client_id"] == client.id

    await db.execute(text("delete from app.connections where id=:id"), {"id": conn_id})
    deletion = await db.scalar(
        select(AuditEvent).where(
            AuditEvent.resource_id == str(conn_id), AuditEvent.action == "delete"
        )
    )
    assert deletion.before_values["name"] == "Renamed ERP"
    assert deletion.after_values is None


async def test_rollback_removes_changes_and_audit_rows(audit_db):
    db, context = audit_db
    async with db.begin_nested() as savepoint:
        row = Client(name=f"Rolled back {uuid4()}")
        db.add(row)
        await db.flush()
        resource_id = str(row.id)
        assert await db.scalar(select(AuditEvent.id).where(AuditEvent.resource_id == resource_id))
        await savepoint.rollback()
    assert (
        await db.scalar(select(AuditEvent.id).where(AuditEvent.resource_id == resource_id)) is None
    )


async def test_orm_bulk_updates_attribution_and_append_only_guards(audit_db):
    db, context = audit_db
    row = Client(name=f"Before {uuid4()}")
    db.add(row)
    await db.flush()
    uid = uuid4()
    identify_actor(uid, "bearer")
    await db.execute(update(Client).where(Client.id == row.id).values(name="After"))
    event = await db.scalar(
        select(AuditEvent).where(
            AuditEvent.resource_id == str(row.id), AuditEvent.action == "update"
        )
    )
    assert event.actor_user_id == uid
    assert event.after_values["name"] == "After"
    for sql in (
        "update app.audit_events set action='tampered' where id=:id",
        "delete from app.audit_events where id=:id",
    ):
        with pytest.raises(DBAPIError):
            async with db.begin_nested():
                await db.execute(text(sql), {"id": event.id})
    assert (await db.get(AuditEvent, event.id)).action == "update"


async def test_all_business_tables_have_triggers_and_public_access_is_denied(audit_db):
    db, _ = audit_db
    names = set(
        (
            await db.scalars(
                text("""
        select event_object_table from information_schema.triggers
        where trigger_schema='app' and action_statement like '%capture_audit_change%'
    """)
            )
        ).all()
    )
    assert names == {
        "clients",
        "client_members",
        "connections",
        "tools",
        "agents",
        "agent_tools",
        "runs",
        "run_steps",
    }
    for role in ("anon", "authenticated"):
        assert not await db.scalar(
            text("select has_table_privilege(:role, 'app.audit_events', 'SELECT')"), {"role": role}
        )
    masked = await db.scalar(
        text("""
        select app.audit_safe_values('{"internal_prompt":"private", "input_schema":
          {"default":"secret"}, "input":"case", "auth_username":"private-user"}'::jsonb)
    """)
    )
    assert set(masked.values()) == {"[REDACTED]"}
