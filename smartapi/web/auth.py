"""认证与用户权限管理

- 用户数据存储于 config/users.yaml（scrypt 加盐密码哈希，不存明文）
- 登录签发 JWT（默认有效期 12 小时，支持注销和用户版本失效）
- 角色模型：
    admin    管理员：全部操作
    executor 执行者：查看 + 执行用例/压测/生成报告
    viewer   观察者：仅只读
- auth_guard 作为 HTTP 中间件统一鉴权（除登录/健康检查外所有 API 必须携带有效 Token）
"""

from __future__ import annotations

import hashlib
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Optional

from fastapi import Request
from fastapi.responses import JSONResponse
from loguru import logger
import jwt

from smartapi.web import db

# 用户与会话存储
_USERS_FILE = Path("config") / "users.yaml"
_ROLES_FILE = Path("config") / "roles.yaml"
try:
    _TOKEN_TTL_SECONDS = max(
        300,
        int(os.environ.get("SMARTAPI_TOKEN_TTL_SECONDS", str(12 * 3600))),
    )
except ValueError:
    _TOKEN_TTL_SECONDS = 12 * 3600
_DEFAULT_ADMIN_USERNAME = "admin"
_DEFAULT_ADMIN_PASSWORD = "admin123"
_JWT_ALGORITHM = "HS256"
_JWT_SECRET = os.environ.get("SMARTAPI_JWT_SECRET") or secrets.token_urlsafe(48)
if os.environ.get("SMARTAPI_ENV", "").lower() in ("prod", "production") and "SMARTAPI_JWT_SECRET" not in os.environ:
    raise RuntimeError("生产环境必须设置 SMARTAPI_JWT_SECRET")
if "SMARTAPI_JWT_SECRET" not in os.environ:
    logger.warning("未设置 SMARTAPI_JWT_SECRET，当前 JWT 密钥仅在本次进程生命周期内有效")

# 角色常量
ROLE_ADMIN = "admin"
ROLE_EXECUTOR = "executor"
ROLE_VIEWER = "viewer"
ROLES = (ROLE_ADMIN, ROLE_EXECUTOR, ROLE_VIEWER)
ROLE_LABELS = {ROLE_ADMIN: "管理员", ROLE_EXECUTOR: "执行者", ROLE_VIEWER: "观察者"}
DEFAULT_ROLES: dict[str, dict[str, Any]] = {
    ROLE_ADMIN: {"name": "管理员", "permissions": ["*"] , "built_in": True},
    ROLE_EXECUTOR: {
        "name": "执行者",
        "permissions": ["execution:run", "reports:generate"],
        "built_in": True,
    },
    ROLE_VIEWER: {"name": "观察者", "permissions": [], "built_in": True},
}

# 无需登录即可访问的路径前缀（白名单）
_PUBLIC_PATHS = (
    "/api/v1/auth/login",
    "/api/v1/health",
)

# 执行者（executor）允许的写操作路径前缀，其余写操作仅管理员可用
_WRITE_PERMISSIONS = (
    ("/api/v1/auth/users", "users:manage"),
    ("/api/v1/auth/roles", "roles:manage"),
    ("/api/v1/auth/password", "account:manage"),
    ("/api/v1/auth/logout", "account:manage"),
    ("/api/v1/cases", "cases:write"),
    ("/api/v1/environments", "environments:write"),
    ("/api/v1/execution", "execution:run"),
    ("/api/v1/reports/generate", "reports:generate"),
    ("/api/v1/mock", "mock:write"),
)


def _required_permission(path: str) -> Optional[str]:
    for prefix, permission in _WRITE_PERMISSIONS:
        if path.startswith(prefix):
            return permission
    return "admin:write"

_lock = threading.RLock()
_revoked_tokens: dict[str, float] = {}
_login_attempts: dict[str, list[float]] = {}
_LOGIN_WINDOW_SECONDS = 15 * 60
_LOGIN_MAX_FAILURES = 5


def validate_password(password: str) -> None:
    if len(password) < 8 or not any(c.isalpha() for c in password) or not any(c.isdigit() for c in password):
        raise ValueError("密码至少 8 位，且必须同时包含字母和数字")


def check_login_rate_limit(client_id: str) -> None:
    now = time.time()
    with _lock:
        attempts = [t for t in _login_attempts.get(client_id, []) if now - t < _LOGIN_WINDOW_SECONDS]
        _login_attempts[client_id] = attempts
        if len(attempts) >= _LOGIN_MAX_FAILURES:
            raise ValueError("登录失败次数过多，请 15 分钟后重试")


def record_login_failure(client_id: str) -> None:
    with _lock:
        _login_attempts.setdefault(client_id, []).append(time.time())


def clear_login_failures(client_id: str) -> None:
    with _lock:
        _login_attempts.pop(client_id, None)


# ================================================================
# 用户存储（config/users.yaml）
# ================================================================


def _load_users() -> dict[str, dict[str, Any]]:
    """读取用户表，文件不存在或非法时返回空表"""
    database_users = db.load_users()
    if database_users is not None:
        return database_users
    if not _USERS_FILE.exists():
        return {}
    try:
        import yaml

        data = yaml.safe_load(_USERS_FILE.read_text(encoding="utf-8")) or {}
        users = data.get("users", {})
        return users if isinstance(users, dict) else {}
    except Exception as e:  # noqa: BLE001
        logger.warning(f"读取用户配置失败: {e}")
        return {}


def _save_users(users: dict[str, dict[str, Any]]) -> None:
    """原子写入用户表（锁保护）"""
    if db.load_users() is not None:
        if all(db.save_user(username, user) for username, user in users.items()):
            return
    import yaml

    with _lock:
        _USERS_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = _USERS_FILE.with_suffix(".tmp")
        tmp.write_text(
            yaml.safe_dump({"users": users}, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        tmp.replace(_USERS_FILE)


def _load_roles() -> dict[str, dict[str, Any]]:
    database_roles = db.load_roles()
    if database_roles is not None:
        return database_roles or dict(DEFAULT_ROLES)
    if _ROLES_FILE.exists():
        try:
            import yaml

            data = yaml.safe_load(_ROLES_FILE.read_text(encoding="utf-8")) or {}
            roles = data.get("roles", {})
            if isinstance(roles, dict) and roles:
                return roles
        except Exception as e:  # noqa: BLE001
            logger.warning(f"读取角色配置失败: {e}")
    return dict(DEFAULT_ROLES)


def _save_roles(roles: dict[str, dict[str, Any]]) -> None:
    if db.load_roles() is not None:
        if all(db.save_role(code, role) for code, role in roles.items()):
            return
    import yaml

    _ROLES_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = _ROLES_FILE.with_suffix(".tmp")
    tmp.write_text(yaml.safe_dump({"roles": roles}, allow_unicode=True, sort_keys=False), encoding="utf-8")
    tmp.replace(_ROLES_FILE)


def ensure_default_roles() -> None:
    roles = _load_roles()
    changed = False
    for code, role in DEFAULT_ROLES.items():
        if code not in roles:
            roles[code] = dict(role)
            changed = True
    if changed:
        _save_roles(roles)


def list_roles() -> list[dict[str, Any]]:
    return [
        {
            "code": code,
            "name": role.get("name", code),
            "permissions": list(role.get("permissions", [])),
            "built_in": bool(role.get("built_in", False)),
        }
        for code, role in sorted(_load_roles().items())
    ]


def create_role(code: str, name: str, permissions: list[str]) -> None:
    code = (code or "").strip()
    name = (name or "").strip()
    permissions = sorted({p.strip() for p in permissions if p and p.strip()})
    if not code or not name:
        raise ValueError("角色编码和名称不能为空")
    if any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for c in code):
        raise ValueError("角色编码只能包含字母、数字、下划线和连字符")
    roles = _load_roles()
    if code in roles:
        raise ValueError(f"角色已存在: {code}")
    roles[code] = {"name": name, "permissions": permissions, "built_in": False}
    _save_roles(roles)


def update_role(code: str, name: Optional[str] = None, permissions: Optional[list[str]] = None) -> None:
    roles = _load_roles()
    if code not in roles:
        raise ValueError(f"角色不存在: {code}")
    if name is not None and not name.strip():
        raise ValueError("角色名称不能为空")
    if name is not None:
        roles[code]["name"] = name.strip()
    if permissions is not None:
        roles[code]["permissions"] = sorted({p.strip() for p in permissions if p and p.strip()})
    _save_roles(roles)
    users = _load_users()
    changed_users = False
    for user in users.values():
        if user.get("role") == code:
            user["auth_version"] = int(user.get("auth_version", 0)) + 1
            changed_users = True
    if changed_users:
        _save_users(users)


def delete_role(code: str) -> None:
    roles = _load_roles()
    if code not in roles:
        raise ValueError(f"角色不存在: {code}")
    if roles[code].get("built_in"):
        raise ValueError("内置角色不能删除")
    users = _load_users()
    if any(info.get("role") == code for info in users.values()):
        raise ValueError("角色仍被用户使用，不能删除")
    del roles[code]
    if db.load_roles() is not None:
        if not db.delete_role(code):
            raise ValueError("角色数据库删除失败")
    else:
        _save_roles(roles)


def role_has_permission(role_code: str, permission: str) -> bool:
    permissions = _load_roles().get(role_code, {}).get("permissions", [])
    return "*" in permissions or permission in permissions


def _hash_password(password: str) -> str:
    """scrypt 加盐哈希，格式: scrypt$<salt_hex>$<hash_hex>"""
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=2**14,
        r=8,
        p=1,
        dklen=32,
    )
    return f"scrypt${salt.hex()}${digest.hex()}"


def _verify_password(password: str, stored: str) -> bool:
    try:
        algo, salt_hex, hash_hex = stored.split("$", 2)
        if algo != "scrypt":
            return False
        digest = hashlib.scrypt(
            password.encode("utf-8"),
            salt=bytes.fromhex(salt_hex),
            n=2**14,
            r=8,
            p=1,
            dklen=32,
        )
        return secrets.compare_digest(digest.hex(), hash_hex)
    except Exception:  # noqa: BLE001
        return False


def ensure_default_admin() -> None:
    """首次启动时创建默认管理员 admin/admin123，并在日志中提示修改密码"""
    with _lock:
        users = _load_users()
        if not users:
            users[_DEFAULT_ADMIN_USERNAME] = {
                "password": _hash_password(_DEFAULT_ADMIN_PASSWORD),
                "role": ROLE_ADMIN,
                "auth_version": 0,
                "must_change_password": True,
                "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
            _save_users(users)
            logger.warning(
                f"[auth] 已创建默认管理员账号 {_DEFAULT_ADMIN_USERNAME}/{_DEFAULT_ADMIN_PASSWORD}，"
                "请登录后立即修改密码并创建团队账号"
            )
        elif _DEFAULT_ADMIN_USERNAME in users and "created_at" not in users[_DEFAULT_ADMIN_USERNAME]:
            users[_DEFAULT_ADMIN_USERNAME]["created_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            _save_users(users)


def list_users() -> list[dict[str, Any]]:
    """返回用户列表（不含密码哈希）"""
    users = _load_users()
    result = []
    for name, info in users.items():
        result.append(
            {
                "username": name,
                "role": info.get("role", ROLE_VIEWER),
                "created_at": info.get("created_at"),
            }
        )
    return sorted(result, key=lambda u: u["username"])


def create_user(username: str, password: str, role: str) -> None:
    """创建用户（已存在则报错）"""
    username = (username or "").strip()
    if not username or not password:
        raise ValueError("用户名和密码不能为空")
    validate_password(password)
    if role not in _load_roles():
        raise ValueError(f"非法角色，可选: {'/'.join(sorted(_load_roles()))}")
    with _lock:
        users = _load_users()
        if username in users:
            raise ValueError(f"用户已存在: {username}")
        users[username] = {
            "password": _hash_password(password),
            "role": role,
            "auth_version": 0,
            "must_change_password": True,
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        _save_users(users)


def update_user(username: str, role: Optional[str] = None, password: Optional[str] = None) -> None:
    """更新用户角色或重置密码"""
    with _lock:
        users = _load_users()
        if username not in users:
            raise ValueError(f"用户不存在: {username}")
        if role is not None:
            if role not in _load_roles():
                raise ValueError(f"非法角色，可选: {'/'.join(sorted(_load_roles()))}")
            users[username]["role"] = role
        if password:
            validate_password(password)
            users[username]["password"] = _hash_password(password)
            users[username]["must_change_password"] = False
        users[username]["auth_version"] = int(users[username].get("auth_version", 0)) + 1
        _save_users(users)


def delete_user(username: str) -> None:
    """删除用户：禁止删除自己与最后一个管理员"""
    with _lock:
        users = _load_users()
        if username not in users:
            raise ValueError(f"用户不存在: {username}")
        if users[username].get("role") == ROLE_ADMIN:
            admins = [n for n, i in users.items() if i.get("role") == ROLE_ADMIN]
            if len(admins) <= 1:
                raise ValueError("不能删除最后一个管理员")
        del users[username]
        if db.load_users() is not None:
            if not db.delete_user(username):
                raise ValueError("用户数据库删除失败")
        else:
            _save_users(users)


# ================================================================
# 会话 Token 管理（内存）
# ================================================================


def authenticate(username: str, password: str) -> Optional[dict[str, Any]]:
    """校验用户名密码，成功返回用户信息"""
    users = _load_users()
    info = users.get(username or "")
    if not info:
        return None
    if not _verify_password(password or "", info.get("password", "")):
        return None
    return {
        "username": username,
        "role": info.get("role", ROLE_VIEWER),
        "auth_version": int(info.get("auth_version", 0)),
        "must_change_password": bool(info.get("must_change_password", False)),
    }


def create_token(username: str, role: str) -> str:
    """签发带用户、角色、版本和过期时间的 JWT"""
    now = int(time.time())
    users = _load_users()
    auth_version = int(users.get(username, {}).get("auth_version", 0))
    return jwt.encode(
        {
            "sub": username,
            "role": role,
            "ver": auth_version,
            "iat": now,
            "exp": now + _TOKEN_TTL_SECONDS,
            "jti": secrets.token_urlsafe(16),
            "type": "access",
        },
        _JWT_SECRET,
        algorithm=_JWT_ALGORITHM,
    )


def revoke_token(token: str) -> None:
    """主动撤销 JWT；过期条目会在后续请求中清理。"""
    if not token:
        return
    with _lock:
        try:
            payload = jwt.decode(
                token,
                _JWT_SECRET,
                algorithms=[_JWT_ALGORITHM],
                options={"verify_exp": False},
            )
        except jwt.PyJWTError:
            return
        jti = payload.get("jti")
        exp = payload.get("exp")
        if isinstance(jti, str) and isinstance(exp, (int, float)):
            _revoked_tokens[jti] = float(exp)
        _cleanup_expired_locked()


def resolve_token(token: str) -> Optional[dict[str, Any]]:
    """校验 JWT 签名、过期时间、撤销状态和用户版本。"""
    if not token:
        return None
    with _lock:
        try:
            payload = jwt.decode(token, _JWT_SECRET, algorithms=[_JWT_ALGORITHM])
        except jwt.PyJWTError:
            return None
        if payload.get("type") != "access":
            return None
        jti = payload.get("jti")
        username = payload.get("sub")
        if not isinstance(jti, str) or not isinstance(username, str) or jti in _revoked_tokens:
            return None
        users = _load_users()
        info = users.get(username)
        if not info or int(payload.get("ver", 0)) != int(info.get("auth_version", 0)):
            return None
        return {
            "username": username,
            "role": info.get("role", ROLE_VIEWER),
            "must_change_password": bool(info.get("must_change_password", False)),
        }


def _cleanup_expired_locked() -> None:
    now = time.time()
    expired = [jti for jti, expires_at in _revoked_tokens.items() if expires_at < now]
    for jti in expired:
        _revoked_tokens.pop(jti, None)


# ================================================================
# HTTP 鉴权中间件与依赖
# ================================================================


def _extract_token(request: Request) -> str:
    auth = request.headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return ""


async def auth_guard(request: Request, call_next):
    """统一鉴权中间件：
    1. 白名单路径（登录/健康检查）直接放行
    2. 其余 /api/v1 请求必须携带有效 Token，否则 401
    3. 按角色控制写操作：viewer 只读；executor 可执行/生成报告；admin 全部
    """
    path = request.url.path
    if not path.startswith("/api/v1/") or path in _PUBLIC_PATHS:
        return await call_next(request)

    user = resolve_token(_extract_token(request))
    if not user:
        return JSONResponse(
            status_code=401,
            content={"detail": "未登录或登录已过期，请重新登录"},
        )

    if (
        user.get("must_change_password")
        and path not in ("/api/v1/auth/me", "/api/v1/auth/password", "/api/v1/auth/logout")
    ):
        return JSONResponse(
            status_code=403,
            content={"detail": "首次登录必须先修改密码", "code": "PASSWORD_CHANGE_REQUIRED"},
        )

    # 角色权限控制
    method = request.method
    if method not in ("GET", "HEAD", "OPTIONS"):
        permission = _required_permission(path)
        if not permission or not role_has_permission(user["role"], permission):
            return JSONResponse(
                status_code=403,
                content={"detail": f"当前角色没有 {permission} 权限"},
            )

    request.state.user = user
    return await call_next(request)


def require_admin(request: Request) -> None:
    """FastAPI 依赖：仅管理员可访问（用于用户管理接口）"""
    user: Optional[dict] = getattr(request.state, "user", None)
    if not user or user.get("role") != ROLE_ADMIN:
        from fastapi import HTTPException

        raise HTTPException(status_code=403, detail="需要管理员权限")


def require_permission(permission: str):
    def dependency(request: Request) -> None:
        user: Optional[dict] = getattr(request.state, "user", None)
        if not user or not role_has_permission(user.get("role", ""), permission):
            from fastapi import HTTPException

            raise HTTPException(status_code=403, detail=f"当前角色没有 {permission} 权限")

    return dependency


require_user_management = require_permission("users:manage")
require_role_management = require_permission("roles:manage")


def current_user(request: Request) -> dict[str, str]:
    """FastAPI 依赖：返回当前登录用户"""
    user: Optional[dict] = getattr(request.state, "user", None)
    if not user:
        from fastapi import HTTPException

        raise HTTPException(status_code=401, detail="未登录")
    return user
