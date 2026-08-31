"""全局应用状态管理"""

from __future__ import annotations

import heapq
import json
import os
import tempfile
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from loguru import logger

from smartapi.core.variables import VariableManager
from smartapi.mock.data_factory import DataFactory
from smartapi.plugins.base import PluginManager
from smartapi.web import db
from smartapi.web.cache import CaseFileCache

# 执行记录持久化保留的最大条数
MAX_PERSISTED_EXECUTIONS = 500


def parse_datetime(value: Optional[str]) -> Optional[datetime]:
    """解析 ISO 格式时间字符串，失败返回 None"""
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except (ValueError, TypeError):
        return None


def atomic_write_json(path: Path, payload):
    """原子写入 JSON 文件（先写临时文件再替换，避免写一半损坏）"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, str(path))
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


class ExecutionRecord:
    """执行记录"""

    def __init__(
        self,
        execution_id: str,
        case_file: str,
        status: str = "pending",
        request_config: Optional[dict[str, Any]] = None,
        retry_of: Optional[str] = None,
    ):
        self.id = execution_id
        self.case_file = case_file
        self.status = status  # pending / running / completed / failed
        self.started_at: Optional[datetime] = None
        self.finished_at: Optional[datetime] = None
        self.result: Optional[dict[str, Any]] = None
        self.error: Optional[str] = None
        self.progress: dict[str, Any] = {
            "total": 0,
            "completed": 0,
            "current_case": None,
        }
        self.request_config = request_config or {}
        self.retry_of = retry_of

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "case_file": self.case_file,
            "status": self.status,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "result": self.result,
            "error": self.error,
            "progress": self.progress,
            "request_config": self.request_config,
            "retry_of": self.retry_of,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ExecutionRecord":
        """从持久化数据恢复记录"""
        record = cls(
            data.get("id", ""),
            data.get("case_file", ""),
            data.get("status", "pending"),
            data.get("request_config") or {},
            data.get("retry_of"),
        )
        record.started_at = parse_datetime(data.get("started_at"))
        record.finished_at = parse_datetime(data.get("finished_at"))
        record.result = data.get("result")
        record.error = data.get("error")
        record.progress = data.get("progress") or record.progress
        return record


class AppState:
    """应用全局状态"""

    def __init__(self):
        self.testcase_dir = Path("testcases")
        self.env_dir = Path("environments")
        self.report_dir = Path("reports")
        self.mock_dir = Path("mock")
        self.data_dir = Path("data")
        self.variable_manager = VariableManager()
        self.data_factory = DataFactory()
        self.plugin_manager = PluginManager()
        self.executions: dict[str, ExecutionRecord] = {}
        self.execution_stop_events: dict[str, threading.Event] = {}
        self.case_cache = CaseFileCache()
        self._lock = threading.Lock()
        self._execution_db_retry_at = 0.0

    def initialize(self):
        """初始化目录"""
        for d in [self.testcase_dir, self.env_dir, self.report_dir, self.mock_dir, self.data_dir]:
            d.mkdir(parents=True, exist_ok=True)
        # 配置了 MySQL 时初始化表结构（失败不影响启动，会回退 JSON）
        if db.load_config():
            db.init_schema()
        self._load_executions()
        logger.info("SmartAPI-Test Web 服务已初始化")

    def cleanup(self):
        # 关闭时兜底持久化一次，避免最后时刻的数据丢失
        try:
            self.persist()
        except Exception:
            pass
        logger.info("SmartAPI-Test Web 服务已关闭")

    def new_execution(
        self,
        case_file: str,
        request_config: Optional[dict[str, Any]] = None,
        retry_of: Optional[str] = None,
    ) -> ExecutionRecord:
        """创建新的执行记录"""
        exec_id = uuid.uuid4().hex[:12]
        record = ExecutionRecord(
            exec_id,
            case_file,
            request_config=request_config,
            retry_of=retry_of,
        )
        with self._lock:
            self.executions[exec_id] = record
            self.execution_stop_events[exec_id] = threading.Event()
            self._trim()
        # 创建即落库，内存仅保留运行中记录
        self.persist_execution(exec_id)
        return record

    def cancel_execution(self, exec_id: str) -> bool:
        """请求取消一个仍在运行的执行任务。"""
        with self._lock:
            record = self.executions.get(exec_id)
            if not record or record.status not in ("pending", "running"):
                return False
            self.execution_stop_events.setdefault(exec_id, threading.Event()).set()
            return True

    def get_execution_stop_event(self, exec_id: str) -> Optional[threading.Event]:
        with self._lock:
            return self.execution_stop_events.get(exec_id)

    def update_execution_progress(self, exec_id: str, **progress: Any) -> None:
        """更新执行进度，并持久化当前状态。"""
        with self._lock:
            record = self.executions.get(exec_id)
            if not record:
                return
            record.progress = {**record.progress, **progress}
        self.persist_execution(exec_id)

    def get_execution(self, exec_id: str) -> Optional[ExecutionRecord]:
        """查询执行记录：优先内存（运行中），其次 MySQL，最后回退 JSON 文件"""
        with self._lock:
            record = self.executions.get(exec_id)
            if record:
                return record
        data = db.get_execution(exec_id)
        if data is not None:
            return ExecutionRecord.from_dict(data)
        for item in self._iter_json_executions():
            if item.get("id") == exec_id:
                return ExecutionRecord.from_dict(item)
        return None

    def list_executions(
        self,
        limit: int = 50,
        status: Optional[str] = None,
        file: Optional[str] = None,
        directory: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """查询执行历史：优先 MySQL 条件查询，失败回退内存 + JSON 文件"""
        records = db.query_executions(limit=limit, status=status, file=file, directory=directory)
        if records is not None:
            return records
        # 回退：合并内存中的运行中记录与 JSON 文件记录
        merged: dict[str, dict[str, Any]] = {}
        with self._lock:
            for r in self.executions.values():
                merged[r.id] = r.to_dict()
        for item in self._iter_json_executions():
            merged[item.get("id", "")] = item
        records = list(merged.values())
        if status:
            records = [r for r in records if r.get("status") == status]
        if file:
            file_lower = file.replace("\\", "/").lower()
            records = [
                r for r in records
                if file_lower in (r.get("case_file") or "").replace("\\", "/").lower()
            ]
        if directory:
            directory_norm = directory.strip("/\\").replace("\\", "/")
            records = [
                r for r in records
                if (r.get("case_file") or "").replace("\\", "/").startswith(directory_norm + "/")
            ]
        records.sort(key=lambda r: r.get("started_at") or "", reverse=True)
        return records[:max(1, limit)]

    def page_executions(
        self,
        page: int = 1,
        page_size: int = 50,
        status: Optional[str] = None,
        file: Optional[str] = None,
        directory: Optional[str] = None,
    ) -> dict[str, Any]:
        """Return a paginated execution history from MySQL or JSON fallback."""
        page = max(1, page)
        page_size = min(max(1, page_size), 200)
        query_page = getattr(db, "query_executions_page", None)
        records = None
        if query_page and time.monotonic() >= self._execution_db_retry_at:
            records = query_page(
                page=page,
                page_size=page_size,
                status=status,
                file=file,
                directory=directory,
            )
            if records is None:
                self._execution_db_retry_at = time.monotonic() + 15
        if records is not None:
            return records
        all_records = self._list_executions_fallback(
            status=status,
            file=file,
            directory=directory,
        )
        total = len(all_records)
        offset = (page - 1) * page_size
        items = all_records[offset : offset + page_size]
        return {
            "total": total,
            "page": page,
            "page_size": page_size,
            "items": items,
            "records": items,
        }

    def _list_executions_fallback(
        self,
        status: Optional[str] = None,
        file: Optional[str] = None,
        directory: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """Read local history without retrying an unavailable database."""
        merged: dict[str, dict[str, Any]] = {}
        with self._lock:
            for record in self.executions.values():
                merged[record.id] = record.to_dict()
        for item in self._iter_json_executions():
            if item.get("id"):
                merged[item["id"]] = item
        records = list(merged.values())
        if status:
            records = [item for item in records if item.get("status") == status]
        if file:
            file_lower = file.replace("\\", "/").lower()
            records = [
                item for item in records
                if file_lower in (item.get("case_file") or "").replace("\\", "/").lower()
            ]
        if directory:
            directory_norm = directory.strip("/\\").replace("\\", "/")
            records = [
                item for item in records
                if (item.get("case_file") or "").replace("\\", "/").startswith(
                    directory_norm + "/"
                )
            ]
        records.sort(key=lambda item: item.get("started_at") or "", reverse=True)
        return records[:MAX_PERSISTED_EXECUTIONS]

    # ---------- 持久化 ----------

    def persist_execution(self, exec_id: str):
        """单条持久化一条执行记录（优先 MySQL，失败回退全量 JSON 写入）"""
        with self._lock:
            record = self.executions.get(exec_id)
            if not record:
                return
            payload = record.to_dict()
        if db.save_execution(payload):
            return
        self.persist()

    def finish_execution(self, exec_id: str):
        """执行结束后落库，并从内存释放（历史记录由数据库/文件按需提供）"""
        self.persist_execution(exec_id)
        with self._lock:
            self.executions.pop(exec_id, None)
            self.execution_stop_events.pop(exec_id, None)

    def persist(self):
        """将运行中的执行记录写入持久化存储（优先 MySQL，失败回退 JSON 文件）"""
        with self._lock:
            records = sorted(
                self.executions.values(),
                key=lambda r: r.started_at or datetime.min,
                reverse=True,
            )[:MAX_PERSISTED_EXECUTIONS]
            payload = [r.to_dict() for r in records]
        if not payload:
            return
        if db.save_executions(payload):
            return
        try:
            atomic_write_json(self.data_dir / "executions.json", payload)
        except Exception as e:
            logger.warning(f"执行记录持久化失败: {e}")

    def _iter_json_executions(self):
        """读取 JSON 持久化文件中的执行记录（回退路径）"""
        path = self.data_dir / "executions.json"
        if not path.exists():
            return
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return
        if isinstance(payload, list):
            yield from payload

    def _load_executions(self):
        """启动时处理服务中断留下的执行记录（标记 failed 写回）。
        历史记录不再全量载入内存，由数据库/文件按需提供。"""
        payload = db.load_executions()
        fallback_json = False
        if payload is None:
            path = self.data_dir / "executions.json"
            if not path.exists():
                return
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError) as e:
                logger.warning(f"执行记录加载失败: {e}")
                return
            fallback_json = True
        if not isinstance(payload, list):
            return
        fixed = 0
        for item in payload:
            if item.get("status") in ("pending", "running"):
                item["status"] = "failed"
                item["error"] = "服务重启，执行中断"
                item["finished_at"] = item.get("finished_at") or datetime.now().isoformat(timespec="seconds")
                fixed += 1
        if not fixed:
            return
        if not fallback_json and db.save_executions(payload):
            logger.info(f"已将 {fixed} 条中断的执行记录标记为 failed")
            return
        # 回退：修正 JSON 文件中的记录
        try:
            path = self.data_dir / "executions.json"
            if path.exists():
                original = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(original, list):
                    ids = {item.get("id") for item in payload}
                    for it in original:
                        if it.get("id") in ids:
                            it["status"] = "failed"
                            it["error"] = "服务重启，执行中断"
                            it["finished_at"] = it.get("finished_at") or datetime.now().isoformat(timespec="seconds")
                    atomic_write_json(path, original)
                    logger.info(f"已将 {fixed} 条中断的执行记录标记为 failed")
        except (json.JSONDecodeError, OSError) as e:
            logger.warning(f"修正执行记录失败: {e}")

    def _trim(self):
        """内存中只保留最近 MAX_PERSISTED_EXECUTIONS 条，防止无限增长"""
        if len(self.executions) <= MAX_PERSISTED_EXECUTIONS:
            return
        key = lambda r: r.started_at or datetime.min
        keep = heapq.nlargest(MAX_PERSISTED_EXECUTIONS, self.executions.values(), key=key)
        self.executions = {r.id: r for r in keep}


# 全局单例
app_state = AppState()
