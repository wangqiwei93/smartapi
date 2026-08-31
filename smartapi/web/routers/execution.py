"""执行管理 API"""

from __future__ import annotations

import json
import os
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query, BackgroundTasks
from loguru import logger
from pydantic import BaseModel, Field

from smartapi.core.executor import ExecutionCancelled, TestExecutor
from smartapi.core.load_test import LoadTestConfig, run_load_test, save_load_test_report
from smartapi.core.parser import TestCaseParser
from smartapi.core.request_detail import CaptureConfig
from smartapi.core.variables import VariableManager
from smartapi.web import db
from smartapi.web import sanitize
from smartapi.web.state import app_state, atomic_write_json
from smartapi.web.path_utils import UnsafePathError, resolve_child_path

router = APIRouter()
_BATCH_MAX_FILES = int(os.environ.get("SMARTAPI_MAX_BATCH_FILES", "1000"))


class RunRequest(BaseModel):
    file: str
    environment: Optional[str] = None
    base_url: Optional[str] = None
    tags: Optional[str] = None
    timeout: float = Field(default=30.0, gt=0, le=300)
    variables: dict = Field(default_factory=dict)


class BatchRunRequest(BaseModel):
    files: list[str] = Field(default_factory=list)
    directory: Optional[str] = None
    environment: Optional[str] = None
    base_url: Optional[str] = None
    tags: Optional[str] = None
    timeout: float = Field(default=30.0, gt=0, le=300)
    concurrency: int = Field(default=1, ge=1, le=100)


class LoadTestRequest(BaseModel):
    """压测请求配置"""

    file: str
    environment: Optional[str] = None
    base_url: Optional[str] = None
    concurrency: int = Field(default=10, ge=1, le=500)
    duration: Optional[float] = Field(default=None, gt=0, le=86400)
    total_requests: Optional[int] = Field(default=None, ge=1, le=10_000_000)
    rps: Optional[float] = Field(default=None, gt=0, le=100_000)
    ramp_up: float = Field(default=0.0, ge=0, le=86400)
    timeout: float = Field(default=30.0, gt=0, le=300)
    capture: Optional[CaptureConfig] = None


def _relative_case_path(case_file: Path) -> str:
    """Return a normalized case path relative to the configured testcase root."""
    testcase_root = app_state.testcase_dir.resolve()
    resolved_file = case_file.resolve()
    try:
        return str(resolved_file.relative_to(testcase_root)).replace("\\", "/")
    except ValueError as exc:
        raise HTTPException(400, f"用例路径超出测试用例目录: {case_file}") from exc


def _build_load_test_config(cfg: dict[str, Any]) -> LoadTestConfig:
    """将压测配置 dict 转为 LoadTestConfig。
    capture 可能为 dict（来自请求体或持久化数据），需显式转成 CaptureConfig 实例，
    因为 LoadTestConfig 是 dataclass，不会自动做类型转换。
    """
    values = {k: v for k, v in cfg.items() if v is not None}
    if isinstance(values.get("capture"), dict):
        values["capture"] = CaptureConfig(**values["capture"])
    return LoadTestConfig(**values)


class LoadTestTask:
    """压测后台任务"""

    def __init__(self, task_id: str, config: dict):
        self.id = task_id
        self.config = config
        self.status = "running"
        self.started_at = datetime.now()
        self.finished_at: Optional[datetime] = None
        self.result: Optional[dict] = None
        self.error: Optional[str] = None
        self.stop_event = threading.Event()

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "config": self.config,
            "status": self.status,
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "result": self.result,
            "error": self.error,
        }


# 压测任务表：内存只保留运行中的任务，历史任务由数据库/文件按需提供
load_test_tasks: dict[str, LoadTestTask] = {}
LOAD_TEST_DATA_FILE = Path("data") / "load_test_tasks.json"
MAX_PERSISTED_LOAD_TESTS = 200


def _save_load_test_tasks():
    """全量持久化运行中的压测任务（优先 MySQL，失败回退 JSON 文件）"""
    tasks = sorted(
        load_test_tasks.values(),
        key=lambda t: t.started_at,
        reverse=True,
    )[:MAX_PERSISTED_LOAD_TESTS]
    payload = [t.to_dict() for t in tasks]
    if not payload:
        return
    if db.save_load_test_tasks(payload):
        return
    try:
        atomic_write_json(LOAD_TEST_DATA_FILE, payload)
    except Exception as e:
        logger.warning(f"压测任务持久化失败: {e}")


def _save_load_test_task(task: LoadTestTask):
    """单条持久化压测任务（优先 MySQL，失败回退全量 JSON 写入）"""
    if db.save_load_test_task(task.to_dict()):
        return
    _save_load_test_tasks()


def _load_load_test_tasks():
    """启动时处理服务中断留下的压测任务（标记 failed 写回）。
    历史任务不再全量载入内存，由数据库/文件按需提供。"""
    payload = db.load_load_test_tasks()
    fallback_json = False
    if payload is None:
        if not LOAD_TEST_DATA_FILE.exists():
            return
        try:
            payload = json.loads(LOAD_TEST_DATA_FILE.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return
        fallback_json = True
    if not isinstance(payload, list):
        return
    fixed = 0
    for item in payload:
        if item.get("status") in ("pending", "running"):
            item["status"] = "failed"
            item["error"] = "服务重启，压测中断"
            item["finished_at"] = item.get("finished_at") or datetime.now().isoformat(timespec="seconds")
            fixed += 1
    if not fixed:
        return
    if not fallback_json and db.save_load_test_tasks(payload):
        logger.info(f"已将 {fixed} 个中断的压测任务标记为 failed")
        return
    # 回退：修正 JSON 文件中的记录
    try:
        if LOAD_TEST_DATA_FILE.exists():
            original = json.loads(LOAD_TEST_DATA_FILE.read_text(encoding="utf-8"))
            if isinstance(original, list):
                ids = {item.get("id") for item in payload}
                for it in original:
                    if it.get("id") in ids:
                        it["status"] = "failed"
                        it["error"] = "服务重启，压测中断"
                        it["finished_at"] = it.get("finished_at") or datetime.now().isoformat(timespec="seconds")
                atomic_write_json(LOAD_TEST_DATA_FILE, original)
                logger.info(f"已将 {fixed} 个中断的压测任务标记为 failed")
    except (json.JSONDecodeError, OSError) as e:
        logger.warning(f"修正压测任务失败: {e}")


# 应用启动时加载历史压测任务
_load_load_test_tasks()


@router.post("/run")
async def run_case(req: RunRequest, background_tasks: BackgroundTasks):
    """执行单个测试用例（异步）"""
    try:
        case_file = resolve_child_path(app_state.testcase_dir, req.file)
    except UnsafePathError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not case_file.exists():
        raise HTTPException(404, f"用例文件不存在: {req.file}")

    record = app_state.new_execution(
        req.file.replace("\\", "/"),
        request_config=req.model_dump(),
    )

    background_tasks.add_task(
        _execute_case_background,
        record.id,
        str(case_file),
        req.environment,
        req.base_url,
        req.timeout,
        req.variables,
    )

    return {"execution_id": record.id, "status": "pending", "message": "执行已提交"}


@router.post("/run-sync")
async def run_case_sync(req: RunRequest):
    """同步执行测试用例（等待结果）"""
    try:
        case_file = resolve_child_path(app_state.testcase_dir, req.file)
    except UnsafePathError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not case_file.exists():
        raise HTTPException(404, f"用例文件不存在: {req.file}")

    record = app_state.new_execution(
        req.file.replace("\\", "/"),
        request_config=req.model_dump(),
    )

    _execute_case_background(
        record.id,
        str(case_file),
        req.environment,
        req.base_url,
        req.timeout,
        req.variables,
    )

    return record.to_dict()


@router.post("/batch")
async def batch_run(req: BatchRunRequest, background_tasks: BackgroundTasks):
    """批量执行测试用例"""
    files = []

    if req.files:
        for f in req.files:
            try:
                fp = resolve_child_path(app_state.testcase_dir, f)
            except UnsafePathError as exc:
                raise HTTPException(400, str(exc)) from exc
            if fp.exists() and fp.is_file():
                files.append(fp)
    elif req.directory:
        try:
            dir_path = resolve_child_path(app_state.testcase_dir, req.directory, allow_directory=True)
        except UnsafePathError as exc:
            raise HTTPException(400, str(exc)) from exc
        if dir_path.is_dir():
            files = [fp for fp, _ in app_state.case_cache.list_case_files(dir_path)]
    else:
        files = [fp for fp, _ in app_state.case_cache.list_case_files(app_state.testcase_dir)]

    if not files:
        raise HTTPException(400, "未找到测试用例文件")
    if len(files) > _BATCH_MAX_FILES:
        raise HTTPException(413, f"批量执行用例数量不能超过 {_BATCH_MAX_FILES}")

    execution_ids = []
    batch_items = []
    for f in files:
        rel_path = _relative_case_path(f)
        record = app_state.new_execution(
            rel_path,
            request_config={
                "environment": req.environment,
                "base_url": req.base_url,
                "timeout": req.timeout,
                "variables": {},
            },
        )
        execution_ids.append(record.id)
        batch_items.append(
            (
                record.id,
                str(f),
                req.environment,
                req.base_url,
                req.timeout,
                {},
            )
        )

    background_tasks.add_task(_run_batch_background, batch_items, req.concurrency)
    return {
        "message": f"已提交 {len(execution_ids)} 个用例执行",
        "execution_ids": execution_ids,
    }


def _run_batch_background(items: list[tuple], concurrency: int) -> None:
    """Run a batch with bounded worker concurrency and wait for all records."""
    workers = max(1, min(concurrency, len(items)))
    with ThreadPoolExecutor(
        max_workers=workers,
        thread_name_prefix="smartapi-execution",
    ) as executor:
        futures = [executor.submit(_execute_case_background, *item) for item in items]
        for future in futures:
            try:
                future.result()
            except Exception as exc:  # noqa: BLE001 - individual execution records its own failure
                logger.exception(f"批量执行任务异常: {exc}")


@router.get("/status/{execution_id}")
async def get_execution_status(execution_id: str):
    """查询执行状态"""
    record = app_state.get_execution(execution_id)
    if not record:
        raise HTTPException(404, f"执行记录不存在: {execution_id}")
    return record.to_dict()


@router.post("/cancel/{execution_id}")
async def cancel_execution(execution_id: str):
    """取消尚未完成的用例执行。"""
    record = app_state.get_execution(execution_id)
    if not record:
        raise HTTPException(404, f"执行记录不存在: {execution_id}")
    if record.status not in ("pending", "running"):
        raise HTTPException(409, f"当前状态不可取消: {record.status}")
    app_state.cancel_execution(execution_id)
    return {"execution_id": execution_id, "status": "cancelling", "message": "已请求取消执行"}


@router.get("/history")
async def execution_history(
    limit: int = Query(50, ge=1, le=500),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    status: Optional[str] = Query(None, description="筛选状态: pending/running/completed/failed"),
    file: Optional[str] = Query(None, description="按用例文件筛选(如 testkit_api/xxx.yaml)"),
    directory: Optional[str] = Query(None, description="按目录筛选(相对 testcase_dir)"),
):
    """执行历史（直接查询数据库，减少内存占用）"""
    effective_page_size = page_size if page_size != 50 or limit == 50 else min(limit, 200)
    return app_state.page_executions(
        page=page,
        page_size=effective_page_size,
        status=status,
        file=file,
        directory=directory,
    )


@router.post("/retry/{execution_id}")
async def retry_execution(execution_id: str, background_tasks: BackgroundTasks):
    original = app_state.get_execution(execution_id)
    if not original:
        raise HTTPException(404, f"execution not found: {execution_id}")
    if original.status not in ("failed", "cancelled"):
        raise HTTPException(409, f"status does not support retry: {original.status}")
    try:
        case_file = resolve_child_path(app_state.testcase_dir, original.case_file)
    except UnsafePathError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not case_file.is_file():
        raise HTTPException(404, f"case file not found: {original.case_file}")
    config = original.request_config or {}
    record = app_state.new_execution(
        original.case_file,
        request_config=config,
        retry_of=execution_id,
    )
    background_tasks.add_task(
        _execute_case_background,
        record.id,
        str(case_file),
        config.get("environment"),
        config.get("base_url"),
        float(config.get("timeout", 30.0)),
        config.get("variables") or {},
    )
    return {"execution_id": record.id, "retry_of": execution_id, "status": "pending"}


@router.post("/load-test")
async def start_load_test(req: LoadTestRequest):
    """启动接口压测（异步任务）"""
    try:
        case_file = resolve_child_path(app_state.testcase_dir, req.file)
    except UnsafePathError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not case_file.exists():
        raise HTTPException(404, f"用例文件不存在: {req.file}")
    if req.duration is None and req.total_requests is None:
        raise HTTPException(400, "duration 与 total_requests 至少指定一个")

    max_active = int(os.environ.get("SMARTAPI_MAX_ACTIVE_LOAD_TESTS", "2"))
    active_count = sum(1 for task in load_test_tasks.values() if task.status == "running")
    if active_count >= max_active:
        raise HTTPException(409, f"active load test limit reached: {max_active}")

    config_dict = {
        "case_file": req.file.replace("\\", "/"),
        "environment": req.environment,
        "base_url": req.base_url,
        "concurrency": req.concurrency,
        "duration": req.duration,
        "total_requests": req.total_requests,
        "rps": req.rps,
        "ramp_up": req.ramp_up,
        "timeout": req.timeout,
        "capture": req.capture.model_dump() if req.capture else CaptureConfig().model_dump(),
    }

    try:
        _build_load_test_config(config_dict).validate()
    except ValueError as e:
        raise HTTPException(400, str(e))

    task_id = uuid.uuid4().hex[:12]
    task = LoadTestTask(task_id, config_dict)
    load_test_tasks[task_id] = task
    _save_load_test_task(task)

    threading.Thread(target=_run_load_test_background, args=(task_id,), daemon=True).start()
    return {"task_id": task_id, "status": "running", "message": "压测已启动"}


@router.get("/load-test/{task_id}")
async def get_load_test(task_id: str):
    """查询压测任务状态与结果（运行中读内存，历史任务读数据库/文件）"""
    task = load_test_tasks.get(task_id)
    if task:
        return task.to_dict()
    data = db.get_load_test_task(task_id)
    if data is not None:
        return data
    if LOAD_TEST_DATA_FILE.exists():
        try:
            payload = json.loads(LOAD_TEST_DATA_FILE.read_text(encoding="utf-8"))
            for item in payload:
                if item.get("id") == task_id:
                    return item
        except (json.JSONDecodeError, OSError):
            pass
    raise HTTPException(404, f"压测任务不存在: {task_id}")


@router.post("/load-test/{task_id}/cancel")
async def cancel_load_test(task_id: str):
    """取消正在运行的压测任务。"""
    task = load_test_tasks.get(task_id)
    if not task:
        data = db.get_load_test_task(task_id)
        if data is None:
            raise HTTPException(404, f"压测任务不存在: {task_id}")
        if data.get("status") != "running":
            raise HTTPException(409, f"当前状态不可取消: {data.get('status')}")
        raise HTTPException(409, "压测任务已不在当前进程中，无法取消")
    if task.status != "running":
        raise HTTPException(409, f"当前状态不可取消: {task.status}")
    task.stop_event.set()
    return {"task_id": task_id, "status": "cancelling", "message": "已请求取消压测"}


def _run_load_test_background(task_id: str):
    """后台运行压测"""
    task = load_test_tasks[task_id]
    cfg = task.config

    def on_progress(summary: dict):
        t = load_test_tasks.get(task_id)
        if t and t.status == "running":
            t.result = {**summary, "report_file": None}

    try:
        # 过滤 None 值，避免 capture 等字段以 None 覆盖 dataclass 默认值；capture 为 dict 时转为实例
        config = _build_load_test_config(cfg)
        result = run_load_test(
            config,
            progress_callback=on_progress,
            testcase_dir=app_state.testcase_dir,
            env_dir=app_state.env_dir,
            stop_event=task.stop_event,
        )
        data = result.to_dict()
        # 上万条样本不随 result 存储，单独入库 + samples.json 兜底
        samples = data.pop("samples", [])
        out_dir = save_load_test_report(
            result, app_state.report_dir, task_id=task_id, samples=samples
        )
        try:
            rel = out_dir.relative_to(app_state.report_dir)
        except ValueError:
            rel = out_dir
        data["report_file"] = str(rel).replace("\\", "/")
        data["sample_count"] = len(samples)
        # 请求详情入库（分页查询），失败时回退 samples.json
        if samples:
            if db.save_load_test_samples(task_id, samples):
                logger.info(f"压测样本已入库: {task_id}, {len(samples)} 条")
            else:
                logger.warning(f"压测样本入库失败，回退 samples.json: {task_id}")
        # 压测报告元数据入库
        report_html = out_dir / "report.html"
        if report_html.exists():
            stat = report_html.stat()
            db.save_report({
                "file": data["report_file"] + "/report.html",
                "kind": "load_test",
                "execution_id": task_id,
                "size": stat.st_size,
                "modified_at": datetime.fromtimestamp(stat.st_mtime).isoformat(sep=" "),
            })
        task.result = data
        task.status = "cancelled" if task.stop_event.is_set() else "completed"
        if task.status == "cancelled":
            task.error = "压测已取消"
    except Exception as e:
        task.status = "failed"
        task.error = str(e)
    finally:
        task.finished_at = datetime.now()
        # 落库后从内存释放，历史任务由数据库/文件按需提供
        _save_load_test_task(task)
        load_test_tasks.pop(task_id, None)


def _execute_case_background(
    exec_id: str,
    case_file: str,
    environment: Optional[str],
    base_url: Optional[str],
    timeout: float,
    extra_variables: dict,
):
    """后台执行用例"""
    record = app_state.get_execution(exec_id)
    if not record:
        return

    record.status = "running"
    record.started_at = datetime.now()

    var_manager = VariableManager()

    # 加载环境配置
    if environment:
        for ext in (".yaml", ".yml"):
            try:
                env_path = resolve_child_path(app_state.env_dir, f"{environment}{ext}")
            except UnsafePathError as exc:
                record.status = "failed"
                record.error = str(exc)
                record.finished_at = datetime.now()
                app_state.finish_execution(exec_id)
                return
            if env_path.exists():
                try:
                    env_config = TestCaseParser.load_environment(env_path)
                    var_manager.set_env_vars(env_config.variables)
                    if not base_url:
                        base_url = env_config.base_url
                except Exception:
                    pass
                break

    if extra_variables:
        var_manager.set_global_vars(extra_variables)

    try:
        data = TestCaseParser.load_file(case_file)

        cases = []
        if "test_cases" in data:
            suite = TestCaseParser.parse_test_suite(data)
            if suite.variables:
                var_manager.set_global_vars(suite.variables)
            cases = suite.test_cases
        elif "steps" in data:
            cases = [TestCaseParser.parse_test_case(data)]

        app_state.update_execution_progress(
            exec_id,
            total=len(cases),
            completed=0,
            current_case=None,
        )
        results = []
        executor = TestExecutor(
            variable_manager=var_manager,
            base_url=base_url or "",
            timeout=timeout,
            stop_event=app_state.get_execution_stop_event(exec_id),
        )

        try:
            for case in cases:
                stop_event = app_state.get_execution_stop_event(exec_id)
                if stop_event and stop_event.is_set():
                    raise ExecutionCancelled("执行已取消")
                app_state.update_execution_progress(
                    exec_id,
                    current_case=getattr(case, "name", None),
                )
                case_result = executor.execute_test_case(case)
                results.append(case_result.model_dump())
                app_state.update_execution_progress(
                    exec_id,
                    completed=len(results),
                    current_case=None,
                )
        finally:
            executor.close()

        total = len(results)
        passed = sum(1 for r in results if r["success"])

        # 敏感信息脱敏后落库（请求/响应体与头中的密码、Token 等不持久化）
        masked_results = []
        for r in results:
            r = dict(r)
            steps = r.get("step_results") or []
            r["step_results"] = [
                sanitize.mask_request_detail(step) if isinstance(step, dict) else step
                for step in steps
            ]
            masked_results.append(r)

        record.result = {
            "total": total,
            "passed": passed,
            "failed": total - passed,
            "pass_rate": round(passed / total * 100, 1) if total else 0,
            "cases": masked_results,
        }
        record.status = "completed" if passed == total else "failed"

    except ExecutionCancelled as e:
        record.status = "cancelled"
        record.error = str(e)
    except Exception as e:
        record.status = "failed"
        record.error = str(e)

    record.finished_at = datetime.now()
    # 落库后从内存释放，历史记录由数据库/文件按需提供
    app_state.finish_execution(exec_id)
