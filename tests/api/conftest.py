"""HTTP contract tests isolate audit persistence; database tests exercise real storage."""

from copy import deepcopy

import pytest

from app.api import audit


@pytest.fixture(autouse=True)
def audit_records(monkeypatch):
    records = []

    async def capture(values):
        records.append(deepcopy(values))

    monkeypatch.setattr(audit, "write_event", capture)
    return records
