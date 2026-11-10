"""Token verification unit tests."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import jwt
import pytest
from fastapi import HTTPException

from app.core import security


def test_hs256_token_verifies_signature_audience_role_and_expiry(monkeypatch):
    monkeypatch.setattr(
        security,
        "get_settings",
        lambda: SimpleNamespace(supabase_jwt_secret="test-secret", supabase_jwks_url=None),
    )
    claims = {
        "sub": str(uuid4()),
        "aud": "authenticated",
        "role": "authenticated",
        "exp": datetime.now(UTC) + timedelta(minutes=1),
    }
    token = jwt.encode(claims, "test-secret", algorithm="HS256")
    assert security.verify_token(token)["sub"] == claims["sub"]
    for changed in (
        {"role": "service_role"},
        {"aud": "other"},
        {"exp": datetime.now(UTC) - timedelta(minutes=1)},
    ):
        with pytest.raises(HTTPException) as exc:
            security.verify_token(jwt.encode(claims | changed, "test-secret", algorithm="HS256"))
        assert exc.value.status_code == 401
