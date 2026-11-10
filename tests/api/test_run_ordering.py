from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.core.security import Ctx
from app.modules.runs.service import list_rows


def make_run(run_id, started_at):
    return SimpleNamespace(
        id=run_id,
        agent_id=uuid4(),
        status="succeeded",
        input="test",
        context={},
        output="done",
        error=None,
        model="test-model",
        provider="gemini",
        model_selection_id=None,
        total_input_tokens=0,
        total_output_tokens=0,
        started_at=started_at,
        finished_at=started_at,
        system_prompt_snapshot="",
    )


class FakeSession:
    def __init__(self, rows, cursor_row=None):
        self.rows = rows
        self.cursor_row = cursor_row
        self.statements = []

    async def execute(self, statement):
        self.statements.append(statement)
        return SimpleNamespace(one_or_none=lambda: self.cursor_row)

    async def scalars(self, statement):
        self.statements.append(statement)
        return SimpleNamespace(all=lambda: self.rows)

    async def scalar(self, statement):
        self.statements.append(statement)
        return 3


@pytest.mark.asyncio
async def test_run_history_defaults_to_newest_started_at_and_uses_stable_cursor():
    client_id = uuid4()
    newest = make_run(uuid4(), datetime.now(UTC))
    older = make_run(uuid4(), newest.started_at - timedelta(minutes=1))
    oldest = make_run(uuid4(), older.started_at - timedelta(minutes=1))
    db = FakeSession([older, oldest], (newest.started_at, newest.id))
    ctx = Ctx(uuid4(), client_id, "viewer", False, ())

    result = await list_rows(
        db, ctx, agent_id=None, status=None, from_=None, to=None, limit=1, cursor=newest.id
    )

    listing_sql = str(db.statements[-1].compile(compile_kwargs={"literal_binds": True}))
    count_sql = str(db.statements[0].compile(compile_kwargs={"literal_binds": True}))
    cursor_sql = str(db.statements[1].compile(compile_kwargs={"literal_binds": True}))
    assert "ORDER BY app.runs.started_at DESC, app.runs.id DESC" in listing_sql
    assert "app.runs.started_at <" in listing_sql
    assert "app.runs.started_at =" in listing_sql
    assert "app.runs.id <" in listing_sql
    assert f"app.runs.client_id = '{client_id.hex}'" in cursor_sql
    assert f"app.runs.client_id = '{client_id.hex}'" in count_sql
    assert result["data"][0]["id"] == older.id
    assert result["next_cursor"] == str(older.id)
    assert result["total"] == 3
