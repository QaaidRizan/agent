from uuid import uuid4

from fastapi.testclient import TestClient

from app.api.dependencies import get_ctx
from app.core.security import Ctx
from app.db.session import get_db
from app.main import app


def test_other_tenant_records_are_not_found():
    client_id = uuid4()
    foreign_id = uuid4()
    statements = []

    class EmptySession:
        async def scalar(self, statement):
            statements.append(str(statement.compile(compile_kwargs={"literal_binds": True})))
            return None

    async def db_override():
        yield EmptySession()

    app.dependency_overrides[get_ctx] = lambda: Ctx(uuid4(), client_id, "viewer", False, ())
    app.dependency_overrides[get_db] = db_override
    try:
        client = TestClient(app)
        for resource in ("connections", "tools", "agents", "runs"):
            response = client.get(f"/api/v1/{resource}/{foreign_id}")
            assert response.status_code == 404
            assert response.json()["error"]["code"] == "not_found"
    finally:
        app.dependency_overrides.clear()
    assert len(statements) == 4
    assert all(client_id.hex in statement for statement in statements)
