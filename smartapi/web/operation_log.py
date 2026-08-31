"""操作日志（审计日志）存储与查询

每次页面写操作（创建/修改/删除/执行等）都会通过 record() 追加一条
JSONL 记录到 logs/operation_logs.jsonl，供前端"操作日志"页面查询。
"""

from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from smartapi.web import db

_LOG_LOCK = threading.Lock()
_LOG_DIR = Path("logs")
_LOG_FILE = _LOG_DIR / "operation_logs.jsonl"

# 写操作动作中文映射（method + path 前缀 -> 动作名）
_ACTION_MAP = [
    (("POST", "/api/v1/cases/folder"), "创建文件夹"),
    (("POST", "/api/v1/cases/validate"), "校验用例"),
    (("POST", "/api/v1/cases/upload"), "上传用例"),
    (("POST", "/api/v1/cases"), "创建用例"),
    (("PUT", "/api/v1/cases"), "更新用例"),
    (("DELETE", "/api/v1/cases"), "删除用例"),
    (("POST", "/api/v1/execution/batch"), "批量执行用例"),
    (("POST", "/api/v1/execution/run-sync"), "执行用例(同步)"),
    (("POST", "/api/v1/execution/run"), "执行用例"),
    (("POST", "/api/v1/environments"), "创建环境"),
    (("PUT", "/api/v1/environments"), "更新环境"),
    (("DELETE", "/api/v1/environments"), "删除环境"),
    (("POST", "/api/v1/reports/generate"), "生成报告"),
    (("DELETE", "/api/v1/reports"), "删除报告"),
    (("POST", "/api/v1/mock"), "Mock 操作"),
    (("PUT", "/api/v1/mock"), "Mock 操作"),
    (("DELETE", "/api/v1/mock"), "Mock 操作"),
]


def map_action(method: str, path: str) -> str:
    """根据请求方法与路径映射中文动作名，未匹配时回退为 'METHOD path'"""
    for (m, prefix), action in _ACTION_MAP:
        if method == m and path.startswith(prefix):
            return action
    return f"{method} {path}"


def _ensure_dir() -> None:
    _LOG_DIR.mkdir(parents=True, exist_ok=True)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def record(
    action: str,
    target: str,
    status: int,
    operator: str = "system",
    detail: Optional[str] = None,
    cost_ms: Optional[int] = None,
    extra: Optional[dict] = None,
) -> None:
    """追加一条操作日志（线程安全）"""
    entry: dict[str, Any] = {
        "id": f"{int(datetime.now().timestamp() * 1000)}-{threading.get_ident()}",
        "time": _now(),
        "action": action,
        "target": target,
        "status": status,
        "operator": operator,
        "detail": detail or "",
        "cost_ms": cost_ms,
    }
    if extra:
        entry["extra"] = extra
    # 优先写入 MySQL，失败回退 JSONL
    if db.append_operation_log(entry):
        return
    try:
        _ensure_dir()
        with _LOG_LOCK:
            with open(_LOG_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError as e:  # pragma: no cover - 写日志失败不影响业务
        print(f"[operation_log] 写入失败: {e}")


def query(
    page: int = 1,
    page_size: int = 50,
    action: Optional[str] = None,
    status: Optional[int] = None,
    keyword: Optional[str] = None,
) -> dict:
    """分页查询操作日志，最新在前。

    返回 {total, page, page_size, items}
    """
    page = max(1, page)
    page_size = min(max(1, page_size), 200)
    # 优先查询 MySQL，失败回退 JSONL
    mysql_result = db.query_operation_logs(page, page_size, action, status, keyword)
    if mysql_result is not None:
        return mysql_result
    entries: list[dict] = []
    if _LOG_FILE.exists():
        with _LOG_LOCK:
            for line in _LOG_FILE.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    entries.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    # 最新在前
    entries.reverse()

    if action:
        entries = [e for e in entries if action in e.get("action", "")]
    if status is not None:
        entries = [e for e in entries if e.get("status") == status]
    if keyword:
        kw = keyword.lower()
        entries = [
            e
            for e in entries
            if kw in (e.get("target") or "").lower()
            or kw in (e.get("detail") or "").lower()
            or kw in (e.get("operator") or "").lower()
            or kw in (e.get("action") or "").lower()
        ]

    total = len(entries)
    start = (page - 1) * page_size
    items = entries[start : start + page_size]
    return {"total": total, "page": page, "page_size": page_size, "items": items}


def stats() -> dict:
    """操作日志统计：总数、成功/失败数、动作分布"""
    mysql_result = db.stats_operation_logs()
    if mysql_result is not None:
        return mysql_result
    if not _LOG_FILE.exists():
        return {"total": 0, "success": 0, "failed": 0, "actions": {}}
    total = success = failed = 0
    actions: dict[str, int] = {}
    with _LOG_LOCK:
        for line in _LOG_FILE.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            total += 1
            if e.get("status", 0) < 400:
                success += 1
            else:
                failed += 1
            a = e.get("action", "未知")
            actions[a] = actions.get(a, 0) + 1
    # 按次数倒序
    actions = dict(sorted(actions.items(), key=lambda kv: kv[1], reverse=True))
    return {"total": total, "success": success, "failed": failed, "actions": actions}


def clear() -> int:
    """清空操作日志，返回清除条数"""
    mysql_count = db.clear_operation_logs()
    if mysql_count is not None:
        return mysql_count
    if not _LOG_FILE.exists():
        return 0
    with _LOG_LOCK:
        content = _LOG_FILE.read_text(encoding="utf-8")
        count = len([l for l in content.splitlines() if l.strip()])
        _LOG_FILE.write_text("", encoding="utf-8")
    return count
