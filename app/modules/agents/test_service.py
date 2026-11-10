"""Classify agent write conflicts using the database constraint identity."""

from types import SimpleNamespace

from sqlalchemy.exc import IntegrityError

from app.modules.agents.service import is_agent_name_conflict


def test_only_duplicate_agent_name_constraint_is_reported_as_name_conflict():
    duplicate_name = IntegrityError(
        "insert",
        {},
        SimpleNamespace(sqlstate="23505", constraint_name="agents_client_id_name_key"),
    )
    provider_check = IntegrityError(
        "update",
        {},
        SimpleNamespace(sqlstate="23514", constraint_name="model_selections_provider_check"),
    )
    other_unique = IntegrityError(
        "update",
        {},
        SimpleNamespace(sqlstate="23505", constraint_name="model_selections_agent_id_key"),
    )

    assert is_agent_name_conflict(duplicate_name)
    assert not is_agent_name_conflict(provider_check)
    assert not is_agent_name_conflict(other_unique)
