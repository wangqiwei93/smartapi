"""Web 认证与 JWT 会话测试"""

import jwt
import pytest
from starlette.responses import PlainTextResponse

from smartapi.web import auth


@pytest.fixture(autouse=True)
def disable_database_for_auth_tests(monkeypatch):
    monkeypatch.setattr(auth.db, "load_users", lambda: None)
    monkeypatch.setattr(auth.db, "load_roles", lambda: None)


@pytest.mark.asyncio
async def test_auth_guard_awaits_downstream_and_rejects_missing_token():
    request = type("Request", (), {"url": type("URL", (), {"path": "/api/v1/execution/history"})(), "headers": {}, "method": "GET"})()

    async def call_next(_):
        return PlainTextResponse("ok")

    response = await auth.auth_guard(request, call_next)

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_auth_guard_awaits_public_downstream():
    request = type("Request", (), {"url": type("URL", (), {"path": "/api/v1/health"})(), "headers": {}, "method": "GET"})()

    async def call_next(_):
        return PlainTextResponse("ok")

    response = await auth.auth_guard(request, call_next)

    assert response.status_code == 200


def test_jwt_token_contains_claims_and_resolves(monkeypatch, tmp_path):
    users_file = tmp_path / "users.yaml"
    monkeypatch.setattr(auth, "_USERS_FILE", users_file)
    auth._revoked_tokens.clear()
    auth.ensure_default_admin()

    token = auth.create_token("admin", auth.ROLE_ADMIN)
    payload = jwt.decode(token, auth._JWT_SECRET, algorithms=[auth._JWT_ALGORITHM])

    assert token.count(".") == 2
    assert payload["sub"] == "admin"
    assert payload["role"] == auth.ROLE_ADMIN
    assert payload["type"] == "access"
    assert auth.resolve_token(token)["username"] == "admin"


def test_logout_revokes_token(monkeypatch, tmp_path):
    monkeypatch.setattr(auth, "_USERS_FILE", tmp_path / "users.yaml")
    auth._revoked_tokens.clear()
    username = "tester_logout"
    auth.create_user(username, "password123", auth.ROLE_VIEWER)
    token = auth.create_token(username, auth.ROLE_VIEWER)

    auth.revoke_token(token)

    assert auth.resolve_token(token) is None


def test_user_update_invalidates_existing_token(monkeypatch, tmp_path):
    monkeypatch.setattr(auth, "_USERS_FILE", tmp_path / "users.yaml")
    auth._revoked_tokens.clear()
    username = "tester_update"
    auth.create_user(username, "password123", auth.ROLE_VIEWER)
    token = auth.create_token(username, auth.ROLE_VIEWER)

    auth.update_user(username, role=auth.ROLE_EXECUTOR)

    assert auth.resolve_token(token) is None
