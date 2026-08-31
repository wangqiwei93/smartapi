"""可配置角色和权限测试"""

import pytest

from smartapi.web import auth


@pytest.fixture(autouse=True)
def disable_database_for_role_tests(monkeypatch):
    monkeypatch.setattr(auth.db, "load_users", lambda: None)
    monkeypatch.setattr(auth.db, "load_roles", lambda: None)


def test_custom_role_permissions(monkeypatch, tmp_path):
    monkeypatch.setattr(auth, "_USERS_FILE", tmp_path / "users.yaml")
    monkeypatch.setattr(auth, "_ROLES_FILE", tmp_path / "roles.yaml")

    auth.create_role("qa_editor", "测试编辑", ["cases:write", "execution:run"])

    assert auth.role_has_permission("qa_editor", "cases:write")
    assert not auth.role_has_permission("qa_editor", "reports:generate")
    assert auth.list_roles()[-1]["code"] == "viewer"


def test_role_cannot_be_deleted_while_assigned(monkeypatch, tmp_path):
    monkeypatch.setattr(auth, "_USERS_FILE", tmp_path / "users.yaml")
    monkeypatch.setattr(auth, "_ROLES_FILE", tmp_path / "roles.yaml")
    auth.create_role("temporary", "临时角色", [])
    auth.create_user("tester_role_assignment", "password123", "temporary")

    try:
        auth.delete_role("temporary")
    except ValueError as exc:
        assert "仍被用户使用" in str(exc)
    else:
        raise AssertionError("已分配角色不应被删除")


def test_builtin_role_cannot_be_deleted(monkeypatch, tmp_path):
    monkeypatch.setattr(auth, "_USERS_FILE", tmp_path / "users.yaml")
    monkeypatch.setattr(auth, "_ROLES_FILE", tmp_path / "roles.yaml")

    try:
        auth.delete_role(auth.ROLE_ADMIN)
    except ValueError as exc:
        assert "内置角色" in str(exc)
    else:
        raise AssertionError("内置角色不应被删除")


def test_role_update_invalidates_assigned_user_token(monkeypatch, tmp_path):
    monkeypatch.setattr(auth, "_USERS_FILE", tmp_path / "users.yaml")
    monkeypatch.setattr(auth, "_ROLES_FILE", tmp_path / "roles.yaml")
    auth.create_role("custom_runner", "自定义执行者", ["execution:run"])
    auth.create_user("role_token_user", "password123", "custom_runner")
    token = auth.create_token("role_token_user", "custom_runner")

    auth.update_role("custom_runner", permissions=[])

    assert auth.resolve_token(token) is None
