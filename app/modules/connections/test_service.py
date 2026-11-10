"""Connection validation and database error classification."""

from types import SimpleNamespace

from sqlalchemy.exc import IntegrityError

from app.modules.connections.schemas import CreateConnection, UpdateConnection
from app.modules.connections.service import (
    is_connection_base_url_violation,
    is_connection_name_conflict,
)


def test_only_connection_name_unique_violation_is_a_name_conflict():
    duplicate = IntegrityError(
        "insert",
        {},
        SimpleNamespace(sqlstate="23505", constraint_name="connections_client_id_name_key"),
    )
    other_unique_violation = IntegrityError(
        "insert", {}, SimpleNamespace(sqlstate="23505", constraint_name="other_constraint")
    )
    foreign_key_violation = IntegrityError(
        "insert",
        {},
        SimpleNamespace(sqlstate="23503", constraint_name="connections_client_id_fkey"),
    )

    assert is_connection_name_conflict(duplicate)
    assert not is_connection_name_conflict(other_unique_violation)
    assert not is_connection_name_conflict(foreign_key_violation)


def test_base_url_check_violation_is_not_a_name_conflict():
    base_url_violation = IntegrityError(
        "update",
        {},
        SimpleNamespace(sqlstate="23514", constraint_name="connections_base_url_check"),
    )

    assert is_connection_base_url_violation(base_url_violation)
    assert not is_connection_name_conflict(base_url_violation)


def test_connection_names_are_trimmed_on_create_and_update():
    create = CreateConnection(
        name="  Acme ERP  ",
        base_url="https://erp.example.com",
        auth_type="bearer",
        secret="redacted-test-secret",
    )
    update = UpdateConnection(name="  Updated ERP  ")

    assert create.name == "Acme ERP"
    assert update.name == "Updated ERP"
