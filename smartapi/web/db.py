"""MySQL 持久化存储层（可选）

在项目根目录 config/database.json 配置 MySQL 后，执行记录 / 压测任务 / 操作日志
将持久化到数据库；未配置、配置缺失或连接失败时，自动回退到原有 JSON 文件存储，
保证功能不中断。

config/database.json 示例：
{
  "enabled": true,
  "host": "192.168.4.143",
  "port": 3306,
  "user": "root",
  "password": "xxx",
  "database": "smartapi",
  "charset": "utf8mb4"
}
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Optional

from loguru import logger

mysql: Any
try:  # pragma: no cover - 驱动缺失时优雅降级
    import mysql.connector as mysql
except ImportError:  # pragma: no cover
    mysql = None  # type: ignore[assignment]
mysql_connector_available = mysql is not None

_CONFIG_PATH = Path("config") / "database.json"
_lock = threading.Lock()
_cached_config: Optional[dict[str, Any]] = None
_config_loaded = False
_db_unavailable_until = 0.0
_db_state_lock = threading.Lock()


def load_config() -> Optional[dict[str, Any]]:
    """读取数据库配置；未启用或配置不完整时返回 None"""
    global _cached_config, _config_loaded
    if _config_loaded:
        return _cached_config
    with _lock:
        if _config_loaded:
            return _cached_config
        _config_loaded = True
        if not _CONFIG_PATH.exists():
            return None
        try:
            cfg = json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as e:
            logger.warning(f"数据库配置读取失败: {e}")
            return None
        if not isinstance(cfg, dict) or not cfg.get("enabled", True):
            return None
        required = ("host", "port", "user", "password", "database")
        if not all(cfg.get(k) for k in required):
            logger.warning("数据库配置不完整，已回退 JSON 存储")
            return None
        _cached_config = cfg
        return _cached_config


def get_connection(timeout: float = 1.0):
    """获取 MySQL 连接；失败返回 None（不抛异常，调用方回退 JSON）"""
    global _db_unavailable_until
    if not mysql_connector_available:
        return None
    cfg = load_config()
    if not cfg:
        return None
    with _db_state_lock:
        if time.monotonic() < _db_unavailable_until:
            return None
    try:
        connection = mysql.connect(
            host=cfg["host"],
            port=int(cfg["port"]),
            user=cfg["user"],
            password=cfg["password"],
            database=cfg["database"],
            charset=cfg.get("charset", "utf8mb4"),
            use_unicode=True,
            connection_timeout=max(
                1,
                int(os.environ.get("SMARTAPI_DB_CONNECT_TIMEOUT", timeout)),
            ),
            autocommit=True,
        )
        with _db_state_lock:
            _db_unavailable_until = 0.0
        return connection
    except Exception as e:  # noqa: BLE001 - 连接失败回退 JSON
        logger.warning(f"MySQL 连接失败（{cfg['host']}:{cfg['port']}）: {e}，回退 JSON 存储")
        return None


def mysql_enabled() -> bool:
    """当前是否启用了 MySQL（配置完整且连接可用）"""
    return get_connection() is not None


def init_schema() -> bool:
    """创建数据库与表结构；成功返回 True"""
    cfg = load_config()
    if not cfg or not mysql_connector_available:
        return False
    db_name = cfg["database"]
    try:
        conn = mysql.connect(
            host=cfg["host"],
            port=int(cfg["port"]),
            user=cfg["user"],
            password=cfg["password"],
            charset=cfg.get("charset", "utf8mb4"),
            use_unicode=True,
            connection_timeout=10,
            autocommit=True,
        )
        cur: Any = conn.cursor()
        cur.execute(
            f"CREATE DATABASE IF NOT EXISTS `{db_name}` "
            "DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
        )
        cur.execute(f"USE `{db_name}`")
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS `executions` (
                `id` VARCHAR(32) NOT NULL COMMENT '执行记录ID',
                `case_file` VARCHAR(500) NOT NULL COMMENT '用例文件路径',
                `status` VARCHAR(20) NOT NULL DEFAULT 'pending' COMMENT '执行状态:pending/running/success/failed',
                `started_at` DATETIME NULL COMMENT '开始时间',
                `finished_at` DATETIME NULL COMMENT '结束时间',
                `result` MEDIUMTEXT NULL COMMENT '执行结果(JSON)',
                `error` TEXT NULL COMMENT '错误信息',
                `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
                PRIMARY KEY (`id`),
                KEY `idx_status` (`status`),
                KEY `idx_started_at` (`started_at`)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS `load_test_tasks` (
                `id` VARCHAR(32) NOT NULL COMMENT '压测任务ID',
                `config` MEDIUMTEXT NULL COMMENT '压测配置(JSON)',
                `status` VARCHAR(20) NOT NULL DEFAULT 'running' COMMENT '任务状态:running/success/failed',
                `started_at` DATETIME NULL COMMENT '开始时间',
                `finished_at` DATETIME NULL COMMENT '结束时间',
                `result` MEDIUMTEXT NULL COMMENT '压测结果(JSON)',
                `error` TEXT NULL COMMENT '错误信息',
                `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
                `deleted` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '软删除标记:0-正常 1-已删除',
                `deleted_at` DATETIME NULL COMMENT '软删除时间',
                PRIMARY KEY (`id`),
                KEY `idx_status` (`status`),
                KEY `idx_started_at` (`started_at`)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS `operation_logs` (
                `id` VARCHAR(64) NOT NULL COMMENT '日志ID',
                `time` DATETIME NOT NULL COMMENT '操作时间',
                `action` VARCHAR(100) NOT NULL COMMENT '操作动作',
                `target` VARCHAR(500) NOT NULL COMMENT '操作对象',
                `status` INT NOT NULL COMMENT '操作状态',
                `operator` VARCHAR(100) NOT NULL DEFAULT 'system' COMMENT '操作人',
                `detail` TEXT NULL COMMENT '操作详情',
                `cost_ms` INT NULL COMMENT '耗时(毫秒)',
                `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
                `deleted` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '软删除标记:0-正常 1-已删除',
                `deleted_at` DATETIME NULL COMMENT '软删除时间',
                PRIMARY KEY (`id`),
                KEY `idx_time` (`time`),
                KEY `idx_action` (`action`),
                KEY `idx_status` (`status`)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS `reports` (
                `file` VARCHAR(255) NOT NULL COMMENT '报告文件名',
                `kind` VARCHAR(20) NOT NULL DEFAULT 'execution' COMMENT '报告类型:execution/load_test',
                `execution_id` VARCHAR(32) NULL COMMENT '关联执行记录ID',
                `size` INT NULL COMMENT '文件大小(字节)',
                `modified_at` DATETIME NULL COMMENT '文件修改时间',
                `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
                `deleted` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '软删除标记:0-正常 1-已删除',
                `deleted_at` DATETIME NULL COMMENT '软删除时间',
                PRIMARY KEY (`file`),
                KEY `idx_kind` (`kind`),
                KEY `idx_created_at` (`created_at`)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS `mock_routes` (
                `id` INT AUTO_INCREMENT NOT NULL COMMENT '路由ID',
                `config_file` VARCHAR(255) NOT NULL COMMENT 'Mock配置文件',
                `path` VARCHAR(500) NOT NULL COMMENT '请求路径',
                `method` VARCHAR(10) NOT NULL DEFAULT 'GET' COMMENT '请求方法:GET/POST/PUT/DELETE',
                `status_code` INT NOT NULL DEFAULT 200 COMMENT '响应状态码',
                `body` MEDIUMTEXT NULL COMMENT '响应体',
                `headers` TEXT NULL COMMENT '响应头(JSON)',
                `delay` FLOAT NOT NULL DEFAULT 0 COMMENT '模拟延迟(秒)',
                `rules` MEDIUMTEXT NULL COMMENT '匹配规则(JSON)',
                `sort` INT NOT NULL DEFAULT 0 COMMENT '排序权重',
                `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
                `deleted` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '软删除标记:0-正常 1-已删除',
                `deleted_at` DATETIME NULL COMMENT '软删除时间',
                PRIMARY KEY (`id`),
                KEY `idx_config_file` (`config_file`)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS `load_test_samples` (
                `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '样本ID',
                `task_id` VARCHAR(32) NOT NULL COMMENT '压测任务ID',
                `seq` INT NOT NULL DEFAULT 0 COMMENT '样本序号(从0开始)',
                `elapsed_sec` DOUBLE NULL COMMENT '相对时间(秒)',
                `latency` DOUBLE NULL COMMENT '耗时(毫秒)',
                `success` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否通过:1-成功 0-失败',
                `status_code` VARCHAR(16) NULL COMMENT 'HTTP状态码',
                `error` TEXT NULL COMMENT '失败原因',
                `request_details` MEDIUMTEXT NULL COMMENT '请求详情(JSON数组)',
                `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
                PRIMARY KEY (`id`),
                KEY `idx_samples_task` (`task_id`),
                KEY `idx_samples_task_status` (`task_id`, `success`)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS `roles` (
                `code` VARCHAR(64) NOT NULL COMMENT '角色编码',
                `name` VARCHAR(100) NOT NULL COMMENT '角色名称',
                `permissions` MEDIUMTEXT NOT NULL COMMENT '权限列表(JSON)',
                `built_in` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否内置角色',
                `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
                `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
                PRIMARY KEY (`code`)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS `users` (
                `username` VARCHAR(100) NOT NULL COMMENT '用户名',
                `password` VARCHAR(255) NOT NULL COMMENT '密码哈希',
                `role` VARCHAR(64) NOT NULL COMMENT '角色编码',
                `auth_version` INT NOT NULL DEFAULT 0 COMMENT '认证版本',
                `must_change_password` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否必须修改密码',
                `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
                `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
                PRIMARY KEY (`username`),
                KEY `idx_users_role` (`role`)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """
        )
        cur.execute(
            "SELECT COUNT(*) FROM `information_schema`.`COLUMNS` "
            "WHERE `TABLE_SCHEMA` = DATABASE() AND `TABLE_NAME` = 'users' "
            "AND `COLUMN_NAME` = 'must_change_password'"
        )
        if cur.fetchone()[0] == 0:
            cur.execute(
                "ALTER TABLE `users` ADD COLUMN `must_change_password` TINYINT(1) NOT NULL DEFAULT 0 "
                "COMMENT '是否必须修改密码'"
            )
        for _table in ("load_test_tasks", "operation_logs", "reports", "mock_routes"):
            _ensure_deleted_column(cur, _table)
        _ensure_execution_columns(cur)
        for _table in ("executions", "load_test_tasks", "operation_logs", "reports", "mock_routes"):
            _ensure_column_comments(cur, _table)
        cur.close()
        conn.close()
        logger.info(f"MySQL 表结构初始化完成: {db_name}")
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning(f"MySQL 表结构初始化失败: {e}")
        return False


def _ensure_deleted_column(cur: Any, table: str) -> None:
    """为已存在的旧表补充软删除字段（deleted / deleted_at）"""
    cur.execute(
        "SELECT COUNT(*) FROM `information_schema`.`COLUMNS` "
        "WHERE `TABLE_SCHEMA` = DATABASE() AND `TABLE_NAME` = %s AND `COLUMN_NAME` = 'deleted'",
        (table,),
    )
    if cur.fetchone()[0] == 0:
        cur.execute(
            f"ALTER TABLE `{table}` "
            "ADD COLUMN `deleted` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '软删除标记:0-正常 1-已删除', "
            "ADD COLUMN `deleted_at` DATETIME NULL COMMENT '软删除时间'"
        )


def _ensure_execution_columns(cur: Any) -> None:
    """Migrate execution metadata columns for existing installations."""
    columns = {
        "progress": "MEDIUMTEXT NULL COMMENT '执行进度(JSON)'",
        "request_config": "MEDIUMTEXT NULL COMMENT '请求配置(JSON)'",
        "retry_of": "VARCHAR(32) NULL COMMENT '重试来源执行ID'",
    }
    for name, definition in columns.items():
        cur.execute(
            "SELECT COUNT(*) FROM `information_schema`.`COLUMNS` "
            "WHERE `TABLE_SCHEMA` = DATABASE() AND `TABLE_NAME` = 'executions' "
            "AND `COLUMN_NAME` = %s",
            (name,),
        )
        if cur.fetchone()[0] == 0:
            cur.execute(f"ALTER TABLE `executions` ADD COLUMN `{name}` {definition}")


# ---------- 表结构字段注释 ----------
# 各表字段的完整定义，用于为已存在的旧表补充缺失注释
_TABLE_COLUMN_COMMENTS: dict[str, dict[str, str]] = {
    "executions": {
        "id": "`id` VARCHAR(32) NOT NULL COMMENT '执行记录ID'",
        "case_file": "`case_file` VARCHAR(500) NOT NULL COMMENT '用例文件路径'",
        "status": "`status` VARCHAR(20) NOT NULL DEFAULT 'pending' COMMENT '执行状态:pending/running/success/failed'",
        "started_at": "`started_at` DATETIME NULL COMMENT '开始时间'",
        "finished_at": "`finished_at` DATETIME NULL COMMENT '结束时间'",
        "result": "`result` MEDIUMTEXT NULL COMMENT '执行结果(JSON)'",
        "error": "`error` TEXT NULL COMMENT '错误信息'",
        "created_at": "`created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间'",
    },
    "load_test_tasks": {
        "id": "`id` VARCHAR(32) NOT NULL COMMENT '压测任务ID'",
        "config": "`config` MEDIUMTEXT NULL COMMENT '压测配置(JSON)'",
        "status": "`status` VARCHAR(20) NOT NULL DEFAULT 'running' COMMENT '任务状态:running/success/failed'",
        "started_at": "`started_at` DATETIME NULL COMMENT '开始时间'",
        "finished_at": "`finished_at` DATETIME NULL COMMENT '结束时间'",
        "result": "`result` MEDIUMTEXT NULL COMMENT '压测结果(JSON)'",
        "error": "`error` TEXT NULL COMMENT '错误信息'",
        "created_at": "`created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间'",
        "deleted": "`deleted` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '软删除标记:0-正常 1-已删除'",
        "deleted_at": "`deleted_at` DATETIME NULL COMMENT '软删除时间'",
    },
    "operation_logs": {
        "id": "`id` VARCHAR(64) NOT NULL COMMENT '日志ID'",
        "time": "`time` DATETIME NOT NULL COMMENT '操作时间'",
        "action": "`action` VARCHAR(100) NOT NULL COMMENT '操作动作'",
        "target": "`target` VARCHAR(500) NOT NULL COMMENT '操作对象'",
        "status": "`status` INT NOT NULL COMMENT '操作状态'",
        "operator": "`operator` VARCHAR(100) NOT NULL DEFAULT 'system' COMMENT '操作人'",
        "detail": "`detail` TEXT NULL COMMENT '操作详情'",
        "cost_ms": "`cost_ms` INT NULL COMMENT '耗时(毫秒)'",
        "created_at": "`created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间'",
        "deleted": "`deleted` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '软删除标记:0-正常 1-已删除'",
        "deleted_at": "`deleted_at` DATETIME NULL COMMENT '软删除时间'",
    },
    "reports": {
        "file": "`file` VARCHAR(255) NOT NULL COMMENT '报告文件名'",
        "kind": "`kind` VARCHAR(20) NOT NULL DEFAULT 'execution' COMMENT '报告类型:execution/load_test'",
        "execution_id": "`execution_id` VARCHAR(32) NULL COMMENT '关联执行记录ID'",
        "size": "`size` INT NULL COMMENT '文件大小(字节)'",
        "modified_at": "`modified_at` DATETIME NULL COMMENT '文件修改时间'",
        "created_at": "`created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间'",
        "deleted": "`deleted` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '软删除标记:0-正常 1-已删除'",
        "deleted_at": "`deleted_at` DATETIME NULL COMMENT '软删除时间'",
    },
    "mock_routes": {
        "id": "`id` INT AUTO_INCREMENT NOT NULL COMMENT '路由ID'",
        "config_file": "`config_file` VARCHAR(255) NOT NULL COMMENT 'Mock配置文件'",
        "path": "`path` VARCHAR(500) NOT NULL COMMENT '请求路径'",
        "method": "`method` VARCHAR(10) NOT NULL DEFAULT 'GET' COMMENT '请求方法:GET/POST/PUT/DELETE'",
        "status_code": "`status_code` INT NOT NULL DEFAULT 200 COMMENT '响应状态码'",
        "body": "`body` MEDIUMTEXT NULL COMMENT '响应体'",
        "headers": "`headers` TEXT NULL COMMENT '响应头(JSON)'",
        "delay": "`delay` FLOAT NOT NULL DEFAULT 0 COMMENT '模拟延迟(秒)'",
        "rules": "`rules` MEDIUMTEXT NULL COMMENT '匹配规则(JSON)'",
        "sort": "`sort` INT NOT NULL DEFAULT 0 COMMENT '排序权重'",
        "created_at": "`created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间'",
        "deleted": "`deleted` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '软删除标记:0-正常 1-已删除'",
        "deleted_at": "`deleted_at` DATETIME NULL COMMENT '软删除时间'",
    },
}


def _ensure_column_comments(cur: Any, table: str) -> None:
    """为已存在的表补充缺失的字段注释（仅对注释为空的列执行 MODIFY）"""
    defs = _TABLE_COLUMN_COMMENTS.get(table, {})
    if not defs:
        return
    for col, definition in defs.items():
        cur.execute(
            "SELECT `COLUMN_COMMENT` FROM `information_schema`.`COLUMNS` "
            "WHERE `TABLE_SCHEMA` = DATABASE() AND `TABLE_NAME` = %s AND `COLUMN_NAME` = %s",
            (table, col),
        )
        row = cur.fetchone()
        if row and not row[0]:  # 列存在但注释为空
            cur.execute(f"ALTER TABLE `{table}` MODIFY COLUMN {definition}")


# ---------- 执行记录 ----------

def save_executions(records: list[dict[str, Any]]) -> bool:
    """全量 upsert 执行记录；成功返回 True"""
    conn = get_connection()
    if not conn:
        return False
    try:
        cur: Any = conn.cursor()
        for r in records:
            cur.execute(
                """
                INSERT INTO `executions`
                    (`id`, `case_file`, `status`, `started_at`, `finished_at`, `result`, `error`,
                     `progress`, `request_config`, `retry_of`)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON DUPLICATE KEY UPDATE
                    `case_file` = VALUES(`case_file`),
                    `status` = VALUES(`status`),
                    `started_at` = VALUES(`started_at`),
                    `finished_at` = VALUES(`finished_at`),
                    `result` = VALUES(`result`),
                    `error` = VALUES(`error`),
                    `progress` = VALUES(`progress`),
                    `request_config` = VALUES(`request_config`),
                    `retry_of` = VALUES(`retry_of`)
                """,
                (
                    r.get("id"),
                    r.get("case_file", ""),
                    r.get("status", "pending"),
                    _norm_datetime(r.get("started_at")),
                    _norm_datetime(r.get("finished_at")),
                    _dump_json(r.get("result")),
                    r.get("error"),
                    _dump_json(r.get("progress") or {}),
                    _dump_json(r.get("request_config") or {}),
                    r.get("retry_of"),
                ),
            )
        cur.close()
        conn.close()
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning(f"执行记录写入 MySQL 失败: {e}")
        try:
            conn.close()
        except Exception:
            pass
        return False


def save_execution(record: dict[str, Any]) -> bool:
    """单条 upsert 执行记录；成功返回 True"""
    return save_executions([record])


def get_execution(exec_id: str) -> Optional[dict[str, Any]]:
    """从 MySQL 查询单条执行记录；不存在或 MySQL 不可用时返回 None"""
    conn = get_connection()
    if not conn:
        return None
    try:
        cur: Any = conn.cursor()
        cur.execute(
            "SELECT `id`, `case_file`, `status`, `started_at`, `finished_at`, `result`, `error`, "
            "`progress`, `request_config`, `retry_of` "
            "FROM `executions` WHERE `id` = %s",
            (exec_id,),
        )
        row = cur.fetchone()
        cur.close()
        conn.close()
        if not row:
            return None
        return {
            "id": row[0],
            "case_file": row[1],
            "status": row[2],
            "started_at": _fmt_datetime(row[3]),
            "finished_at": _fmt_datetime(row[4]),
            "result": _load_json(row[5]),
            "error": row[6],
            "progress": _load_json(row[7]) or {},
            "request_config": _load_json(row[8]) or {},
            "retry_of": row[9],
        }
    except Exception as e:  # noqa: BLE001
        logger.warning(f"执行记录从 MySQL 查询失败: {e}")
        try:
            conn.close()
        except Exception:
            pass
        return None


def query_executions(
    limit: int = 50,
    status: Optional[str] = None,
    file: Optional[str] = None,
    directory: Optional[str] = None,
) -> Optional[list[dict[str, Any]]]:
    """从 MySQL 按条件查询执行记录（最新在前，最多 limit 条）；MySQL 不可用时返回 None"""
    conn = get_connection()
    if not conn:
        return None
    try:
        where: list[str] = []
        params: list[Any] = []
        if status:
            where.append("`status` = %s")
            params.append(status)
        if file:
            where.append("`case_file` LIKE %s")
            params.append(f"%{file.replace(chr(92), '/')}%")
        if directory:
            where.append("`case_file` LIKE %s")
            params.append(f"{directory.strip('/')}/%")
        where_sql = f"WHERE {' AND '.join(where)}" if where else ""
        limit = min(max(1, limit), 500)
        cur: Any = conn.cursor()
        cur.execute(
            "SELECT `id`, `case_file`, `status`, `started_at`, `finished_at`, `result`, `error`, "
            "`progress`, `request_config`, `retry_of` "
            f"FROM `executions` {where_sql} ORDER BY `started_at` DESC LIMIT %s",
            [*params, limit],
        )
        rows = cur.fetchall()
        cur.close()
        conn.close()
        return [
            {
                "id": row[0],
                "case_file": row[1],
                "status": row[2],
                "started_at": _fmt_datetime(row[3]),
                "finished_at": _fmt_datetime(row[4]),
                "result": _load_json(row[5]),
                "error": row[6],
                "progress": _load_json(row[7]) or {},
                "request_config": _load_json(row[8]) or {},
                "retry_of": row[9],
            }
            for row in rows
        ]
    except Exception as e:  # noqa: BLE001
        logger.warning(f"执行记录从 MySQL 查询失败: {e}")
        try:
            conn.close()
        except Exception:
            pass
        return None


def query_executions_page(
    page: int = 1,
    page_size: int = 50,
    status: Optional[str] = None,
    file: Optional[str] = None,
    directory: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    """Query execution history with total count and pagination metadata."""
    conn = get_connection()
    if not conn:
        return None
    try:
        page = max(1, int(page))
        page_size = min(max(1, int(page_size)), 200)
        where: list[str] = []
        params: list[Any] = []
        if status:
            where.append("`status` = %s")
            params.append(status)
        if file:
            where.append("`case_file` LIKE %s")
            params.append(f"%{file.replace(chr(92), '/')}%")
        if directory:
            directory_norm = directory.strip("/\\")
            where.append("`case_file` LIKE %s")
            params.append(f"{directory_norm}/%")
        where_sql = f"WHERE {' AND '.join(where)}" if where else ""
        cur: Any = conn.cursor()
        cur.execute(f"SELECT COUNT(*) FROM `executions` {where_sql}", params)
        total = int(cur.fetchone()[0])
        offset = (page - 1) * page_size
        cur.execute(
            "SELECT `id`, `case_file`, `status`, `started_at`, `finished_at`, `result`, `error`, "
            "`progress`, `request_config`, `retry_of` "
            f"FROM `executions` {where_sql} ORDER BY `started_at` DESC LIMIT %s OFFSET %s",
            [*params, page_size, offset],
        )
        rows = cur.fetchall()
        cur.close()
        conn.close()
        items = [
            {
                "id": row[0],
                "case_file": row[1],
                "status": row[2],
                "started_at": _fmt_datetime(row[3]),
                "finished_at": _fmt_datetime(row[4]),
                "result": _load_json(row[5]),
                "error": row[6],
                "progress": _load_json(row[7]) or {},
                "request_config": _load_json(row[8]) or {},
                "retry_of": row[9],
            }
            for row in rows
        ]
        return {
            "total": total,
            "page": page,
            "page_size": page_size,
            "items": items,
            "records": items,
        }
    except Exception as e:  # noqa: BLE001
        logger.warning(f"执行记录分页查询失败: {e}")
        try:
            conn.close()
        except Exception:
            pass
        return None


def load_executions() -> Optional[list[dict[str, Any]]]:
    """从 MySQL 加载全部执行记录；MySQL 不可用时返回 None"""
    conn = get_connection()
    if not conn:
        return None
    try:
        cur: Any = conn.cursor()
        cur.execute(
            "SELECT `id`, `case_file`, `status`, `started_at`, `finished_at`, `result`, `error`, "
            "`progress`, `request_config`, `retry_of` "
            "FROM `executions` ORDER BY `started_at` DESC"
        )
        rows = cur.fetchall()
        cur.close()
        conn.close()
        return [
            {
                "id": row[0],
                "case_file": row[1],
                "status": row[2],
                "started_at": _fmt_datetime(row[3]),
                "finished_at": _fmt_datetime(row[4]),
                "result": _load_json(row[5]),
                "error": row[6],
                "progress": _load_json(row[7]) or {},
                "request_config": _load_json(row[8]) or {},
                "retry_of": row[9],
            }
            for row in rows
        ]
    except Exception as e:  # noqa: BLE001
        logger.warning(f"执行记录从 MySQL 加载失败: {e}")
        try:
            conn.close()
        except Exception:
            pass
        return None


# ---------- 压测任务 ----------

def save_load_test_tasks(tasks: list[dict[str, Any]]) -> bool:
    """全量 upsert 压测任务；成功返回 True"""
    conn = get_connection()
    if not conn:
        return False
    try:
        cur: Any = conn.cursor()
        for t in tasks:
            cur.execute(
                """
                INSERT INTO `load_test_tasks`
                    (`id`, `config`, `status`, `started_at`, `finished_at`, `result`, `error`)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON DUPLICATE KEY UPDATE
                    `config` = VALUES(`config`),
                    `status` = VALUES(`status`),
                    `started_at` = VALUES(`started_at`),
                    `finished_at` = VALUES(`finished_at`),
                    `result` = VALUES(`result`),
                    `error` = VALUES(`error`),
                    `deleted` = 0,
                    `deleted_at` = NULL
                """,
                (
                    t.get("id"),
                    _dump_json(t.get("config")),
                    t.get("status", "running"),
                    _norm_datetime(t.get("started_at")),
                    _norm_datetime(t.get("finished_at")),
                    _dump_json(t.get("result")),
                    t.get("error"),
                ),
            )
        cur.close()
        conn.close()
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning(f"压测任务写入 MySQL 失败: {e}")
        try:
            conn.close()
        except Exception:
            pass
        return False


def save_load_test_task(task: dict[str, Any]) -> bool:
    """单条 upsert 压测任务；成功返回 True"""
    return save_load_test_tasks([task])


def delete_load_test_task(task_id: str) -> bool:
    """从 MySQL 删除压测任务；成功返回 True"""
    conn = get_connection()
    if not conn:
        return False
    try:
        cur: Any = conn.cursor()
        cur.execute(
            "UPDATE `load_test_tasks` SET `deleted` = 1, `deleted_at` = NOW() "
            "WHERE `id` = %s AND `deleted` = 0",
            (task_id,),
        )
        cur.close()
        conn.close()
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning(f"压测任务删除失败: {e}")
        try:
            conn.close()
        except Exception:
            pass
        return False


def get_load_test_task(task_id: str) -> Optional[dict[str, Any]]:
    """从 MySQL 查询单条压测任务；不存在或 MySQL 不可用时返回 None"""
    conn = get_connection()
    if not conn:
        return None
    try:
        cur: Any = conn.cursor()
        cur.execute(
            "SELECT `id`, `config`, `status`, `started_at`, `finished_at`, `result`, `error` "
            "FROM `load_test_tasks` WHERE `id` = %s AND `deleted` = 0",
            (task_id,),
        )
        row = cur.fetchone()
        cur.close()
        conn.close()
        if not row:
            return None
        return {
            "id": row[0],
            "config": _load_json(row[1]) or {},
            "status": row[2],
            "started_at": _fmt_datetime(row[3]),
            "finished_at": _fmt_datetime(row[4]),
            "result": _load_json(row[5]),
            "error": row[6],
        }
    except Exception as e:  # noqa: BLE001
        logger.warning(f"压测任务从 MySQL 查询失败: {e}")
        try:
            conn.close()
        except Exception:
            pass
        return None


def load_load_test_tasks() -> Optional[list[dict[str, Any]]]:
    """从 MySQL 加载全部压测任务；MySQL 不可用时返回 None"""
    conn = get_connection()
    if not conn:
        return None
    try:
        cur: Any = conn.cursor()
        cur.execute(
            "SELECT `id`, `config`, `status`, `started_at`, `finished_at`, `result`, `error` "
            "FROM `load_test_tasks` WHERE `deleted` = 0 ORDER BY `started_at` DESC"
        )
        rows = cur.fetchall()
        cur.close()
        conn.close()
        return [
            {
                "id": row[0],
                "config": _load_json(row[1]) or {},
                "status": row[2],
                "started_at": _fmt_datetime(row[3]),
                "finished_at": _fmt_datetime(row[4]),
                "result": _load_json(row[5]),
                "error": row[6],
            }
            for row in rows
        ]
    except Exception as e:  # noqa: BLE001
        logger.warning(f"压测任务从 MySQL 加载失败: {e}")
        try:
            conn.close()
        except Exception:
            pass
        return None


# ---------- 压测样本（请求详情） ----------

def save_load_test_samples(task_id: str, samples: list[dict[str, Any]]) -> bool:
    """批量写入压测样本（分批，每批 500 条）；成功返回 True"""
    if not samples:
        return True
    conn = get_connection()
    if not conn:
        return False
    try:
        cur: Any = conn.cursor()
        rows = [
            (
                task_id,
                i,
                float(s.get("elapsed_sec") or 0),
                float(s.get("latency") or 0),
                1 if s.get("success") else 0,
                str(s.get("status_code")) if s.get("status_code") is not None else None,
                s.get("error") or None,
                _dump_json(s.get("request_details")) if s.get("request_details") is not None else None,
            )
            for i, s in enumerate(samples)
        ]
        for start in range(0, len(rows), 500):
            cur.executemany(
                """
                INSERT INTO `load_test_samples`
                    (`task_id`, `seq`, `elapsed_sec`, `latency`, `success`, `status_code`, `error`, `request_details`)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                rows[start : start + 500],
            )
        cur.close()
        conn.close()
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning(f"压测样本写入 MySQL 失败: {e}")
        try:
            conn.close()
        except Exception:
            pass
        return False


def query_load_test_samples(
    task_id: str,
    page: int = 1,
    page_size: int = 50,
    success: Optional[bool] = None,
    status_code: Optional[str] = None,
    min_latency: Optional[float] = None,
    step: Optional[str] = None,
    sort: Optional[str] = None,
    order: str = "asc",
) -> Optional[dict[str, Any]]:
    """从 MySQL 分页查询压测样本；MySQL 不可用时返回 None"""
    conn = get_connection()
    if not conn:
        return None
    try:
        page = max(1, page)
        page_size = min(max(1, page_size), 200)
        where: list[str] = ["`task_id` = %s"]
        params: list[Any] = [task_id]
        if success is not None:
            where.append("`success` = %s")
            params.append(1 if success else 0)
        if status_code:
            where.append("`status_code` = %s")
            params.append(status_code)
        if min_latency:
            where.append("`latency` >= %s")
            params.append(float(min_latency))
        if step:
            where.append("`request_details` LIKE %s")
            params.append(f"%{step}%")
        where_sql = f"WHERE {' AND '.join(where)}"
        # 排序字段白名单，防注入
        sort_col = "id"
        if sort in ("seq", "elapsed_sec", "latency", "status_code", "success"):
            sort_col = f"`{sort}`"
        order_sql = "ASC" if order.lower() == "asc" else "DESC"
        cur: Any = conn.cursor()
        cur.execute(f"SELECT COUNT(*) FROM `load_test_samples` {where_sql}", params)
        total = cur.fetchone()[0]
        offset = (page - 1) * page_size
        cur.execute(
            "SELECT `id`, `seq`, `elapsed_sec`, `latency`, `success`, `status_code`, `error`, `request_details` "
            f"FROM `load_test_samples` {where_sql} ORDER BY {sort_col} {order_sql}, `id` ASC "
            "LIMIT %s OFFSET %s",
            [*params, page_size, offset],
        )
        rows = cur.fetchall()
        cur.close()
        conn.close()
        items = [
            {
                "seq": row[1],
                "elapsed_sec": row[2],
                "latency": row[3],
                "success": bool(row[4]),
                "status_code": row[5],
                "error": row[6],
                "request_details": _load_json(row[7]),
            }
            for row in rows
        ]
        return {"total": total, "page": page, "page_size": page_size, "items": items}
    except Exception as e:  # noqa: BLE001
        logger.warning(f"压测样本从 MySQL 查询失败: {e}")
        try:
            conn.close()
        except Exception:
            pass
        return None


def load_all_load_test_samples(task_id: str) -> Optional[list[dict[str, Any]]]:
    """加载某个压测任务的全部请求详情样本（按 seq 升序），用于报告导出；
    MySQL 不可用时返回 None，调用方回退 samples.json"""
    conn = get_connection()
    if not conn:
        return None
    try:
        cur: Any = conn.cursor()
        cur.execute(
            "SELECT `seq`, `elapsed_sec`, `latency`, `success`, `status_code`, `error`, `request_details` "
            "FROM `load_test_samples` WHERE `task_id` = %s ORDER BY `seq` ASC",
            (task_id,),
        )
        rows = cur.fetchall()
        cur.close()
        conn.close()
        return [
            {
                "seq": row[0],
                "elapsed_sec": row[1],
                "latency": row[2],
                "success": bool(row[3]),
                "status_code": row[4],
                "error": row[5],
                "request_details": _load_json(row[6]),
            }
            for row in rows
        ]
    except Exception as e:  # noqa: BLE001
        logger.warning(f"压测样本从 MySQL 全量加载失败: {e}")
        try:
            conn.close()
        except Exception:
            pass
        return None


def delete_load_test_samples(task_id: str) -> bool:
    """物理删除某个压测任务的全部样本（与任务软删除联动）；成功返回 True"""
    conn = get_connection()
    if not conn:
        return False
    try:
        cur: Any = conn.cursor()
        cur.execute("DELETE FROM `load_test_samples` WHERE `task_id` = %s", (task_id,))
        cur.close()
        conn.close()
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning(f"压测样本删除失败: {e}")
        try:
            conn.close()
        except Exception:
            pass
        return False


# ---------- 操作日志 ----------

def append_operation_log(entry: dict[str, Any]) -> bool:
    """追加一条操作日志到 MySQL；成功返回 True"""
    conn = get_connection()
    if not conn:
        return False
    try:
        cur: Any = conn.cursor()
        cur.execute(
            """
            INSERT INTO `operation_logs`
                (`id`, `time`, `action`, `target`, `status`, `operator`, `detail`, `cost_ms`)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                entry.get("id"),
                _norm_datetime(entry.get("time")),
                entry.get("action", ""),
                entry.get("target", ""),
                int(entry.get("status", 0)),
                entry.get("operator", "system"),
                entry.get("detail"),
                entry.get("cost_ms"),
            ),
        )
        cur.close()
        conn.close()
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning(f"操作日志写入 MySQL 失败: {e}")
        try:
            conn.close()
        except Exception:
            pass
        return False


def query_operation_logs(
    page: int = 1,
    page_size: int = 50,
    action: Optional[str] = None,
    status: Optional[int] = None,
    keyword: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    """从 MySQL 分页查询操作日志；MySQL 不可用时返回 None"""
    conn = get_connection()
    if not conn:
        return None
    try:
        page = max(1, page)
        page_size = min(max(1, page_size), 200)
        where: list[str] = ["`deleted` = 0"]
        params: list[Any] = []
        if action:
            where.append("`action` LIKE %s")
            params.append(f"%{action}%")
        if status is not None:
            where.append("`status` = %s")
            params.append(int(status))
        if keyword:
            kw = f"%{keyword}%"
            where.append("(`target` LIKE %s OR `detail` LIKE %s OR `operator` LIKE %s)")
            params.extend([kw, kw, kw])
        where_sql = f"WHERE {' AND '.join(where)}" if where else ""
        cur: Any = conn.cursor()
        cur.execute(f"SELECT COUNT(*) FROM `operation_logs` {where_sql}", params)
        total = cur.fetchone()[0]
        offset = (page - 1) * page_size
        cur.execute(
            f"SELECT `id`, `time`, `action`, `target`, `status`, `operator`, `detail`, `cost_ms` "
            f"FROM `operation_logs` {where_sql} ORDER BY `time` DESC LIMIT %s OFFSET %s",
            [*params, page_size, offset],
        )
        rows = cur.fetchall()
        cur.close()
        conn.close()
        items = [
            {
                "id": row[0],
                "time": _fmt_datetime(row[1]),
                "action": row[2],
                "target": row[3],
                "status": row[4],
                "operator": row[5],
                "detail": row[6],
                "cost_ms": row[7],
            }
            for row in rows
        ]
        return {"total": total, "page": page, "page_size": page_size, "items": items}
    except Exception as e:  # noqa: BLE001
        logger.warning(f"操作日志从 MySQL 查询失败: {e}")
        try:
            conn.close()
        except Exception:
            pass
        return None


def stats_operation_logs() -> Optional[dict[str, Any]]:
    """从 MySQL 统计操作日志；MySQL 不可用时返回 None"""
    conn = get_connection()
    if not conn:
        return None
    try:
        cur: Any = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM `operation_logs` WHERE `deleted` = 0")
        total = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM `operation_logs` WHERE `deleted` = 0 AND `status` < 400")
        success = cur.fetchone()[0]
        cur.execute(
            "SELECT `action`, COUNT(*) FROM `operation_logs` WHERE `deleted` = 0 "
            "GROUP BY `action` ORDER BY COUNT(*) DESC"
        )
        actions = dict(cur.fetchall())
        cur.close()
        conn.close()
        return {"total": total, "success": success, "failed": total - success, "actions": actions}
    except Exception as e:  # noqa: BLE001
        logger.warning(f"操作日志统计失败: {e}")
        try:
            conn.close()
        except Exception:
            pass
        return None


def clear_operation_logs() -> Optional[int]:
    """清空操作日志，返回清除条数；MySQL 不可用时返回 None"""
    conn = get_connection()
    if not conn:
        return None
    try:
        cur: Any = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM `operation_logs` WHERE `deleted` = 0")
        count = cur.fetchone()[0]
        cur.execute("UPDATE `operation_logs` SET `deleted` = 1, `deleted_at` = NOW() WHERE `deleted` = 0")
        cur.close()
        conn.close()
        return count
    except Exception as e:  # noqa: BLE001
        logger.warning(f"清空操作日志失败: {e}")
        try:
            conn.close()
        except Exception:
            pass
        return None


# ---------- 用户与角色 ----------

def load_users() -> Optional[dict[str, dict[str, Any]]]:
    """从 MySQL 加载用户；数据库不可用时返回 None。"""
    conn = get_connection()
    if not conn:
        return None
    try:
        cur: Any = conn.cursor()
        cur.execute("SELECT `username`, `password`, `role`, `auth_version`, `must_change_password`, `created_at` FROM `users`")
        rows = cur.fetchall()
        cur.close()
        conn.close()
        return {
            row[0]: {
                "password": row[1],
                "role": row[2],
                "auth_version": int(row[3] or 0),
                "must_change_password": bool(row[4]),
                "created_at": _fmt_datetime(row[5]),
            }
            for row in rows
        }
    except Exception as e:  # noqa: BLE001
        logger.warning(f"用户从 MySQL 加载失败: {e}")
        try:
            conn.close()
        except Exception:
            pass
        return None


def save_user(username: str, user: dict[str, Any]) -> bool:
    """新增或更新一个 MySQL 用户。"""
    conn = get_connection()
    if not conn:
        return False
    try:
        cur: Any = conn.cursor()
        cur.execute(
            """
            INSERT INTO `users` (`username`, `password`, `role`, `auth_version`, `must_change_password`)
            VALUES (%s, %s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                `password` = VALUES(`password`), `role` = VALUES(`role`),
                `auth_version` = VALUES(`auth_version`),
                `must_change_password` = VALUES(`must_change_password`)
            """,
            (username, user.get("password", ""), user.get("role", "viewer"), int(user.get("auth_version", 0)), int(bool(user.get("must_change_password", False)))),
        )
        cur.close()
        conn.close()
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning(f"用户写入 MySQL 失败: {e}")
        try:
            conn.close()
        except Exception:
            pass
        return False


def delete_user(username: str) -> bool:
    """删除 MySQL 用户；成功返回 True。"""
    conn = get_connection()
    if not conn:
        return False
    try:
        cur: Any = conn.cursor()
        cur.execute("DELETE FROM `users` WHERE `username` = %s", (username,))
        cur.close()
        conn.close()
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning(f"用户从 MySQL 删除失败: {e}")
        try:
            conn.close()
        except Exception:
            pass
        return False


def load_roles() -> Optional[dict[str, dict[str, Any]]]:
    """从 MySQL 加载角色；数据库不可用时返回 None。"""
    conn = get_connection()
    if not conn:
        return None
    try:
        cur: Any = conn.cursor()
        cur.execute("SELECT `code`, `name`, `permissions`, `built_in` FROM `roles`")
        rows = cur.fetchall()
        cur.close()
        conn.close()
        return {
            row[0]: {
                "name": row[1],
                "permissions": _load_json(row[2]) or [],
                "built_in": bool(row[3]),
            }
            for row in rows
        }
    except Exception as e:  # noqa: BLE001
        logger.warning(f"角色从 MySQL 加载失败: {e}")
        try:
            conn.close()
        except Exception:
            pass
        return None


def save_role(code: str, role: dict[str, Any]) -> bool:
    """新增或更新一个 MySQL 角色。"""
    conn = get_connection()
    if not conn:
        return False
    try:
        cur: Any = conn.cursor()
        cur.execute(
            """
            INSERT INTO `roles` (`code`, `name`, `permissions`, `built_in`)
            VALUES (%s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                `name` = VALUES(`name`), `permissions` = VALUES(`permissions`),
                `built_in` = VALUES(`built_in`)
            """,
            (code, role.get("name", code), _dump_json(role.get("permissions", [])), int(bool(role.get("built_in")))),
        )
        cur.close()
        conn.close()
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning(f"角色写入 MySQL 失败: {e}")
        try:
            conn.close()
        except Exception:
            pass
        return False


def delete_role(code: str) -> bool:
    """删除 MySQL 角色；成功返回 True。"""
    conn = get_connection()
    if not conn:
        return False
    try:
        cur: Any = conn.cursor()
        cur.execute("DELETE FROM `roles` WHERE `code` = %s", (code,))
        cur.close()
        conn.close()
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning(f"角色从 MySQL 删除失败: {e}")
        try:
            conn.close()
        except Exception:
            pass
        return False


# ---------- 报告 ----------

def save_report(record: dict[str, Any]) -> bool:
    """写入（或更新）报告元数据到 MySQL；成功返回 True"""
    conn = get_connection()
    if not conn:
        return False
    try:
        cur: Any = conn.cursor()
        cur.execute(
            """
            INSERT INTO `reports`
                (`file`, `kind`, `execution_id`, `size`, `modified_at`)
            VALUES (%s, %s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                `kind` = VALUES(`kind`),
                `execution_id` = VALUES(`execution_id`),
                `size` = VALUES(`size`),
                `modified_at` = VALUES(`modified_at`),
                `deleted` = 0,
                `deleted_at` = NULL
            """,
            (
                record.get("file", ""),
                record.get("kind", "execution"),
                record.get("execution_id"),
                record.get("size"),
                _norm_datetime(record.get("modified_at")),
            ),
        )
        cur.close()
        conn.close()
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning(f"报告元数据写入 MySQL 失败: {e}")
        try:
            conn.close()
        except Exception:
            pass
        return False


def list_reports() -> Optional[list[dict[str, Any]]]:
    """从 MySQL 查询报告列表（最新在前）；MySQL 不可用时返回 None"""
    conn = get_connection()
    if not conn:
        return None
    try:
        cur: Any = conn.cursor()
        cur.execute(
            "SELECT `file`, `kind`, `execution_id`, `size`, `modified_at`, `created_at` "
            "FROM `reports` WHERE `deleted` = 0 ORDER BY `created_at` DESC"
        )
        rows = cur.fetchall()
        cur.close()
        conn.close()
        return [
            {
                "file": row[0],
                "kind": row[1],
                "execution_id": row[2],
                "size": row[3],
                "modified": _fmt_datetime(row[4]),
                "created_at": _fmt_datetime(row[5]),
            }
            for row in rows
        ]
    except Exception as e:  # noqa: BLE001
        logger.warning(f"报告列表从 MySQL 查询失败: {e}")
        try:
            conn.close()
        except Exception:
            pass
        return None


def query_reports_page(
    page: int = 1,
    page_size: int = 50,
    keyword: Optional[str] = None,
    kind: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    """Query report metadata with pagination."""
    conn = get_connection()
    if not conn:
        return None
    try:
        page = max(1, page)
        page_size = min(max(1, page_size), 200)
        where = ["`deleted` = 0"]
        params: list[Any] = []
        if keyword:
            where.append("`file` LIKE %s")
            params.append(f"%{keyword}%")
        if kind:
            where.append("`kind` = %s")
            params.append(kind)
        where_sql = " AND ".join(where)
        cur: Any = conn.cursor()
        cur.execute(f"SELECT COUNT(*) FROM `reports` WHERE {where_sql}", params)
        total = int(cur.fetchone()[0])
        offset = (page - 1) * page_size
        cur.execute(
            "SELECT `file`, `kind`, `execution_id`, `size`, `modified_at`, `created_at` "
            f"FROM `reports` WHERE {where_sql} ORDER BY `created_at` DESC LIMIT %s OFFSET %s",
            [*params, page_size, offset],
        )
        rows = cur.fetchall()
        cur.close()
        conn.close()
        items = [
            {
                "file": row[0],
                "kind": row[1],
                "execution_id": row[2],
                "size": row[3] or 0,
                "modified": _fmt_datetime(row[4]),
                "created_at": _fmt_datetime(row[5]),
            }
            for row in rows
        ]
        return {"total": total, "page": page, "page_size": page_size, "items": items}
    except Exception as e:  # noqa: BLE001
        logger.warning(f"报告分页查询失败: {e}")
        try:
            conn.close()
        except Exception:
            pass
        return None


def delete_report(file_name: str) -> bool:
    """从 MySQL 删除报告元数据；成功返回 True"""
    conn = get_connection()
    if not conn:
        return False
    try:
        cur: Any = conn.cursor()
        cur.execute(
            "UPDATE `reports` SET `deleted` = 1, `deleted_at` = NOW() "
            "WHERE `file` = %s AND `deleted` = 0",
            (file_name,),
        )
        cur.close()
        conn.close()
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning(f"报告元数据删除失败: {e}")
        try:
            conn.close()
        except Exception:
            pass
        return False


# ---------- Mock 路由 ----------

def replace_mock_routes(config_file: str, routes: list[dict[str, Any]]) -> bool:
    """整体覆盖某个 Mock 配置的全部路由（物理先删后插，保持顺序）；
    属于数据覆盖同步而非用户删除操作，因此不使用软删除。成功返回 True"""
    conn = get_connection()
    if not conn:
        return False
    try:
        cur: Any = conn.cursor()
        cur.execute("DELETE FROM `mock_routes` WHERE `config_file` = %s", (config_file,))
        for i, r in enumerate(routes):
            cur.execute(
                """
                INSERT INTO `mock_routes`
                    (`config_file`, `path`, `method`, `status_code`, `body`, `headers`, `delay`, `rules`, `sort`)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    config_file,
                    r.get("path", ""),
                    r.get("method", "GET"),
                    int(r.get("status_code", 200)),
                    _dump_json(r.get("body")),
                    _dump_json(r.get("headers")),
                    float(r.get("delay", 0)),
                    _dump_json(r.get("rules")),
                    i,
                ),
            )
        cur.close()
        conn.close()
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning(f"Mock 路由写入 MySQL 失败: {e}")
        try:
            conn.close()
        except Exception:
            pass
        return False


def list_mock_routes(config_file: Optional[str] = None) -> Optional[list[dict[str, Any]]]:
    """从 MySQL 查询 Mock 路由；可按配置文件过滤；MySQL 不可用时返回 None"""
    conn = get_connection()
    if not conn:
        return None
    try:
        cur: Any = conn.cursor()
        if config_file:
            cur.execute(
                "SELECT `id`, `config_file`, `path`, `method`, `status_code`, `body`, `headers`, `delay`, `rules` "
                "FROM `mock_routes` WHERE `config_file` = %s AND `deleted` = 0 ORDER BY `sort` ASC",
                (config_file,),
            )
        else:
            cur.execute(
                "SELECT `id`, `config_file`, `path`, `method`, `status_code`, `body`, `headers`, `delay`, `rules` "
                "FROM `mock_routes` WHERE `deleted` = 0 ORDER BY `config_file` ASC, `sort` ASC"
            )
        rows = cur.fetchall()
        cur.close()
        conn.close()
        return [
            {
                "id": row[0],
                "config_file": row[1],
                "path": row[2],
                "method": row[3],
                "status_code": row[4],
                "body": _load_json(row[5]),
                "headers": _load_json(row[6]),
                "delay": row[7],
                "rules": _load_json(row[8]) or [],
            }
            for row in rows
        ]
    except Exception as e:  # noqa: BLE001
        logger.warning(f"Mock 路由从 MySQL 查询失败: {e}")
        try:
            conn.close()
        except Exception:
            pass
        return None


def list_mock_configs() -> Optional[list[dict[str, Any]]]:
    """从 MySQL 聚合 Mock 配置文件（含路由数）；MySQL 不可用时返回 None"""
    conn = get_connection()
    if not conn:
        return None
    try:
        cur: Any = conn.cursor()
        cur.execute(
            "SELECT `config_file`, COUNT(*) FROM `mock_routes` "
            "WHERE `deleted` = 0 GROUP BY `config_file` ORDER BY `config_file` ASC"
        )
        rows = cur.fetchall()
        cur.close()
        conn.close()
        return [
            {"file": row[0], "routes_count": row[1]}
            for row in rows
        ]
    except Exception as e:  # noqa: BLE001
        logger.warning(f"Mock 配置列表从 MySQL 查询失败: {e}")
        try:
            conn.close()
        except Exception:
            pass
        return None


def delete_mock_routes_by_file(config_file: str) -> bool:
    """从 MySQL 删除某个 Mock 配置的全部路由；成功返回 True"""
    conn = get_connection()
    if not conn:
        return False
    try:
        cur: Any = conn.cursor()
        cur.execute(
            "UPDATE `mock_routes` SET `deleted` = 1, `deleted_at` = NOW() "
            "WHERE `config_file` = %s AND `deleted` = 0",
            (config_file,),
        )
        cur.close()
        conn.close()
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning(f"Mock 路由删除失败: {e}")
        try:
            conn.close()
        except Exception:
            pass
        return False


# ---------- 工具 ----------

def _norm_datetime(value: Any) -> Any:
    """将 ISO 8601 字符串（带 T）标准化为 MySQL DATETIME 可接受的格式"""
    if isinstance(value, str):
        return value.replace("T", " ")
    return value


def _dump_json(value: Any) -> Optional[str]:
    if value is None:
        return None
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(value)


def _load_json(value: Optional[str]) -> Any:
    if not value:
        return None
    try:
        return json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return value


def _fmt_datetime(value: Any) -> Optional[str]:
    if value is None:
        return None
    return value.isoformat(sep=" ") if hasattr(value, "isoformat") else str(value)
