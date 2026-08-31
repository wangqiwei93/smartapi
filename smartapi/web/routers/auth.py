"""认证与用户管理接口

- POST /auth/login            登录，签发 Token
- POST /auth/logout           注销当前会话
- GET  /auth/me               当前用户信息
- PUT  /auth/password         修改当前用户密码
- 以下仅管理员：
- GET    /auth/users          用户列表
- POST   /auth/users          创建用户
- PUT    /auth/users/{name}   修改角色 / 重置密码
- DELETE /auth/users/{name}   删除用户
- GET    /auth/roles          角色列表
- POST   /auth/roles          创建角色
- PUT    /auth/roles/{code}   修改角色
- DELETE /auth/roles/{code}   删除角色
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from smartapi.web import auth as auth_service

router = APIRouter(prefix="/auth", tags=["auth"])


# ================================================================
# 请求模型
# ================================================================


class LoginRequest(BaseModel):
    username: str = Field(description="用户名")
    password: str = Field(description="密码")


class PasswordChangeRequest(BaseModel):
    old_password: str = Field(description="原密码")
    new_password: str = Field(description="新密码")


class UserCreateRequest(BaseModel):
    username: str = Field(description="用户名")
    password: str = Field(description="初始密码")
    role: str = Field(default=auth_service.ROLE_VIEWER, description="角色: admin/executor/viewer")


class UserUpdateRequest(BaseModel):
    role: Optional[str] = Field(default=None, description="新角色")
    password: Optional[str] = Field(default=None, description="重置密码")


class RoleCreateRequest(BaseModel):
    code: str = Field(description="角色编码")
    name: str = Field(description="角色名称")
    permissions: list[str] = Field(default_factory=list, description="权限码列表")


class RoleUpdateRequest(BaseModel):
    name: Optional[str] = Field(default=None, description="角色名称")
    permissions: Optional[list[str]] = Field(default=None, description="权限码列表")


# ================================================================
# 登录 / 会话
# ================================================================


@router.post("/login")
def login(body: LoginRequest, request: Request):
    client_id = request.client.host if request.client else "unknown"
    try:
        auth_service.check_login_rate_limit(client_id)
    except ValueError as e:
        from fastapi import HTTPException

        raise HTTPException(status_code=429, detail=str(e)) from e
    user = auth_service.authenticate(body.username, body.password)
    if not user:
        auth_service.record_login_failure(client_id)
        from fastapi import HTTPException

        raise HTTPException(status_code=401, detail="用户名或密码错误")
    auth_service.clear_login_failures(client_id)
    token = auth_service.create_token(user["username"], user["role"])
    return {
        "token": token,
        "expires_in": auth_service._TOKEN_TTL_SECONDS,
        "username": user["username"],
        "role": user["role"],
        "role_label": auth_service.ROLE_LABELS.get(user["role"], user["role"]),
        "must_change_password": user.get("must_change_password", False),
    }


@router.post("/logout")
def logout(request: Request):
    from smartapi.web.auth import _extract_token

    auth_service.revoke_token(_extract_token(request))
    return {"ok": True}


@router.get("/me")
def me(user: dict = Depends(auth_service.current_user)):
    return {
        "username": user["username"],
        "role": user["role"],
        "role_label": auth_service.ROLE_LABELS.get(user["role"], user["role"]),
        "must_change_password": user.get("must_change_password", False),
    }


@router.put("/password")
def change_password(body: PasswordChangeRequest, user: dict = Depends(auth_service.current_user)):
    from fastapi import HTTPException

    if not auth_service.authenticate(user["username"], body.old_password):
        raise HTTPException(status_code=400, detail="原密码错误")
    if body.new_password == body.old_password:
        raise HTTPException(status_code=400, detail="新密码不能与原密码相同")
    try:
        auth_service.update_user(user["username"], password=body.new_password)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    token = auth_service.create_token(user["username"], user["role"])
    return {
        "ok": True,
        "detail": "密码已修改",
        "token": token,
        "expires_in": auth_service._TOKEN_TTL_SECONDS,
    }


# ================================================================
# 用户管理（仅管理员）
# ================================================================


@router.get("/users")
def get_users(_: None = Depends(auth_service.require_user_management)):
    return auth_service.list_users()


@router.post("/users")
def post_user(body: UserCreateRequest, _: None = Depends(auth_service.require_user_management)):
    from fastapi import HTTPException

    try:
        auth_service.create_user(body.username, body.password, body.role)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"ok": True, "detail": f"用户 {body.username} 已创建"}


@router.put("/users/{username}")
def put_user(username: str, body: UserUpdateRequest, request: Request, _: None = Depends(auth_service.require_user_management)):
    from fastapi import HTTPException

    if not body.role and not body.password:
        raise HTTPException(status_code=400, detail="请提供要修改的角色或新密码")
    try:
        auth_service.update_user(username, role=body.role, password=body.password)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    # 若自己被降权或密码被重置，吊销当前会话
    me = auth_service.current_user(request)
    if me["username"] == username:
        from smartapi.web.auth import _extract_token

        auth_service.revoke_token(_extract_token(request))
    return {"ok": True, "detail": f"用户 {username} 已更新"}


@router.delete("/users/{username}")
def delete_user(username: str, request: Request, _: None = Depends(auth_service.require_user_management)):
    from fastapi import HTTPException

    me = auth_service.current_user(request)
    if me["username"] == username:
        raise HTTPException(status_code=400, detail="不能删除当前登录账号")
    try:
        auth_service.delete_user(username)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"ok": True, "detail": f"用户 {username} 已删除"}


@router.get("/roles")
def get_roles(_: None = Depends(auth_service.require_role_management)):
    return auth_service.list_roles()


@router.post("/roles")
def post_role(body: RoleCreateRequest, _: None = Depends(auth_service.require_role_management)):
    from fastapi import HTTPException

    try:
        auth_service.create_role(body.code, body.name, body.permissions)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"ok": True, "detail": f"角色 {body.code} 已创建"}


@router.put("/roles/{code}")
def put_role(code: str, body: RoleUpdateRequest, _: None = Depends(auth_service.require_role_management)):
    from fastapi import HTTPException

    if body.name is None and body.permissions is None:
        raise HTTPException(status_code=400, detail="请提供要修改的角色名称或权限")
    try:
        auth_service.update_role(code, body.name, body.permissions)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"ok": True, "detail": f"角色 {code} 已更新"}


@router.delete("/roles/{code}")
def remove_role(code: str, _: None = Depends(auth_service.require_role_management)):
    from fastapi import HTTPException

    try:
        auth_service.delete_role(code)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"ok": True, "detail": f"角色 {code} 已删除"}
