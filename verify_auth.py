"""临时验证脚本：认证/鉴权/角色控制/CORS/脱敏"""

from fastapi.testclient import TestClient

from smartapi.web.app import create_app

app = create_app()
client = TestClient(app)


def check(label: str, status: int, actual: int) -> None:
    mark = "PASS" if status == actual else "FAIL"
    print(f"[{mark}] {label}: expect={status} actual={actual}")
    assert status == actual, f"{label} failed"


with client:
    # 1. 无 Token 访问受保护接口 → 401
    r = client.get("/api/v1/cases")
    check("未登录访问 /cases", 401, r.status_code)

    # 2. 健康检查放行
    r = client.get("/api/v1/health")
    check("健康检查放行", 200, r.status_code)

    # 3. 错误密码 → 401
    r = client.post("/api/v1/auth/login", json={"username": "admin", "password": "wrong"})
    check("错误密码登录", 401, r.status_code)

    # 4. 正确登录 → 200 + token
    r = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    check("管理员登录", 200, r.status_code)
    token = r.json()["token"]
    assert token, "token 为空"
    print("   token:", token[:12] + "...")

    headers = {"Authorization": f"Bearer {token}"}

    # 5. 带 Token 访问 → 200
    r = client.get("/api/v1/cases", headers=headers)
    check("带 Token 访问 /cases", 200, r.status_code)

    # 6. /me
    r = client.get("/api/v1/auth/me", headers=headers)
    check("获取当前用户", 200, r.status_code)
    print("   me:", r.json())

    # 7. 无效 Token → 401
    r = client.get("/api/v1/cases", headers={"Authorization": "Bearer invalid-token"})
    check("无效 Token", 401, r.status_code)

    # 8. 创建只读用户，验证 viewer 无写权限
    r = client.post(
        "/api/v1/auth/users",
        headers=headers,
        json={"username": "viewer1", "password": "viewer123", "role": "viewer"},
    )
    check("管理员创建 viewer 用户", 200, r.status_code)

    r = client.post("/api/v1/auth/login", json={"username": "viewer1", "password": "viewer123"})
    viewer_token = r.json()["token"]
    vh = {"Authorization": f"Bearer {viewer_token}"}

    r = client.get("/api/v1/cases", headers=vh)
    check("viewer 只读访问", 200, r.status_code)

    r = client.post("/api/v1/cases", headers=vh, json={"filename": "x.yaml", "content": "name: x"})
    check("viewer 写操作被拒", 403, r.status_code)

    # 9. viewer 不能访问用户管理
    r = client.get("/api/v1/auth/users", headers=vh)
    check("viewer 访问用户管理被拒", 403, r.status_code)

    # 10. 登录操作日志脱敏（登录 body 含密码，不应出现在日志 detail）
    from smartapi.web import operation_log

    logs = operation_log.list_logs(limit=50)
    raw = str(logs)
    assert "admin123" not in raw, "登录密码出现在操作日志中！"
    assert "viewer123" not in raw, "登录密码出现在操作日志中！"
    print("[PASS] 操作日志已脱敏（无明文密码）")

    # 11. 清理 viewer 用户
    r = client.delete("/api/v1/auth/users/viewer1", headers=headers)
    check("删除 viewer 用户", 200, r.status_code)

    # 12. 不能删除自己
    r = client.delete("/api/v1/auth/users/admin", headers=headers)
    check("禁止删除自己", 400, r.status_code)

print("\n全部验证通过 ✅")
