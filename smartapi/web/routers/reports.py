"""报告管理 API"""

from __future__ import annotations

import json
import csv
import io
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse, Response, FileResponse

from smartapi.core.load_test import render_load_test_report_html
from smartapi.core.models import TestCaseResult
from smartapi.report.html_report import HtmlReportGenerator
from smartapi.web import db
from smartapi.web.state import app_state
from smartapi.web.path_utils import UnsafePathError, resolve_child_path

router = APIRouter()


def _to_timestamp(value: Any) -> Optional[float]:
    """将 ISO 字符串 / 时间戳统一转为 Unix 时间戳（秒）"""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        dt = datetime.fromisoformat(str(value).replace(" ", "T"))
        return dt.timestamp()
    except ValueError:
        return None


def _to_iso_datetime(value: Any) -> Optional[str]:
    """将 Unix 时间戳 / ISO 字符串统一转为 DATETIME 可接受的字符串"""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value).isoformat(sep=" ")
        except (ValueError, OSError):
            return None
    return str(value).replace("T", " ")


@router.get("")
async def list_reports(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    keyword: Optional[str] = Query(None),
    kind: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
):
    """列出所有报告（优先查数据库，失败回退目录扫描）"""
    page = getattr(page, "default", page)
    page_size = getattr(page_size, "default", page_size)
    page = max(1, int(page))
    page_size = min(max(1, int(page_size)), 200)
    paged = None if status else db.query_reports_page(
        page=page,
        page_size=page_size,
        keyword=keyword,
        kind=kind,
    )
    if paged is not None:
        reports = [
            {
                "file": item["file"],
                "size": item.get("size") or 0,
                "modified": _to_timestamp(item.get("modified")),
                "kind": item.get("kind"),
                "execution_id": item.get("execution_id"),
            }
            for item in paged["items"]
        ]
        if status:
            reports = _filter_reports(reports, status=status)
        return {**paged, "reports": reports}
    items = db.list_reports()
    if items is not None:
        reports = [
            {
                "file": item["file"],
                "size": item.get("size") or 0,
                "modified": _to_timestamp(item.get("modified")),
                "kind": item.get("kind"),
                "execution_id": item.get("execution_id"),
            }
            for item in items
        ]
        reports = _filter_reports(reports, keyword=keyword, kind=kind, status=status)
        total = len(reports)
        offset = (page - 1) * page_size
        reports = reports[offset : offset + page_size]
        return {
            "total": total,
            "page": page,
            "page_size": page_size,
            "items": reports,
            "reports": reports,
        }

    report_dir = app_state.report_dir
    if not report_dir.exists():
        return {"total": 0, "page": page, "page_size": page_size, "items": [], "reports": []}

    reports = []
    # 按修改时间倒序（最新生成的报告排最前）
    for f in sorted(
        report_dir.rglob("*.html"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    ):
        stat = f.stat()
        relative_name = str(f.relative_to(report_dir)).replace("\\", "/")
        reports.append({
            "file": relative_name,
            "size": stat.st_size,
            "modified": stat.st_mtime,
            "kind": "load_test" if f.name == "report.html" and f.parent.name.startswith("load_test_") else "execution",
        })

    reports = _filter_reports(reports, keyword=keyword, kind=kind, status=status)
    total = len(reports)
    offset = (page - 1) * page_size
    reports = reports[offset : offset + page_size]
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": reports,
        "reports": reports,
    }


def _filter_reports(
    reports: list[dict[str, Any]],
    *,
    keyword: Optional[str] = None,
    kind: Optional[str] = None,
    status: Optional[str] = None,
) -> list[dict[str, Any]]:
    keyword_lower = (keyword or "").strip().lower()
    return [
        report
        for report in reports
        if (not keyword_lower or keyword_lower in str(report.get("file", "")).lower())
        and (not kind or report.get("kind") == kind)
        and (not status or _report_status(report.get("file", "")) == status)
    ]


def _report_status(file_name: str) -> str:
    """Infer a report status from its persisted result metadata when available."""
    try:
        report_file = _resolve_report_file(file_name)
        result_file = report_file.parent / "result.json"
        if result_file.is_file():
            data = json.loads(result_file.read_text(encoding="utf-8"))
            return "failed" if int(data.get("failed_count", 0)) > 0 else "passed"
    except (OSError, ValueError, HTTPException):
        pass
    return "unknown"


def _resolve_report_file(file_name: str) -> Path:
    """解析报告路径：若指向压测报告目录，则定位到目录下的 report.html。

    压测报告以目录形式保存（reports/load_test_<时间戳>/），内含
    result.json 与 report.html。前端可能传入目录名（来自压测任务
    result.report_file）或完整路径（来自报告列表 r.file），此处统一
    归一化，避免对目录调用 read_text 触发 PermissionError。
    """
    normalized_name = _normalize_report_reference(file_name)
    try:
        report_file = resolve_child_path(
            app_state.report_dir,
            normalized_name,
            allow_directory=True,
        )
    except UnsafePathError as exc:
        raise HTTPException(400, str(exc)) from exc
    # 指向目录时，自动定位到目录下的 report.html
    if report_file.is_dir():
        html = report_file / "report.html"
        if html.is_file():
            return html
    return report_file


def _normalize_report_reference(file_name: str) -> str:
    """Normalize report references copied from API URLs or frontend state."""
    value = (file_name or "").replace("\\", "/").strip().lstrip("/")
    while value.startswith("api/v1/"):
        value = value[len("api/v1/"):]
    for prefix in ("reports/view/", "reports/"):
        if value.startswith(prefix):
            value = value[len(prefix):]
            break
    return value


@router.get("/view/{file_name:path}")
async def view_report(file_name: str):
    """查看 HTML 报告"""
    report_file = _resolve_report_file(file_name)
    if not report_file.is_file():
        raise HTTPException(404, f"报告不存在: {file_name}")

    standalone = _build_standalone_report(report_file)
    if standalone is not None:
        return HTMLResponse(standalone)

    content = report_file.read_text(encoding="utf-8")
    return HTMLResponse(content)


@router.get("/download/{file_name:path}")
async def download_report(file_name: str):
    """下载报告文件"""
    report_file = _resolve_report_file(file_name)
    if not report_file.is_file():
        raise HTTPException(404, f"报告不存在: {file_name}")

    # 压测报告目录下的 report.html：生成完整版（内联全部请求详情样本），
    # 保证下载后离线打开也能查看/筛选/排序请求详情数据；
    # 需携带 Content-Disposition: attachment，否则浏览器直接打开页面而非下载
    if report_file.name == "report.html":
        complete = _build_standalone_report(report_file)
        if complete is not None:
            return Response(
                content=complete,
                media_type="text/html",
                headers={
                    "Content-Disposition": f'attachment; filename="{report_file.name}"'
                },
            )

    return FileResponse(
        path=str(report_file),
        filename=report_file.name,
        media_type="text/html",
    )


def _build_standalone_report(report_file: Path) -> Optional[str]:
    """为压测报告目录下的 report.html 生成完整版 HTML（内联全部请求详情样本）。

    数据来源优先级：MySQL 全量样本 > 目录下 samples.json；二者均不可用时返回 None
    （调用方保持原样下载在线版 report.html）。
    """
    report_dir = report_file.parent
    data: dict[str, Any] = {}
    result_json = report_dir / "result.json"
    if result_json.is_file():
        try:
            data = json.loads(result_json.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
    if not data:
        return None
    task_id = data.get("task_id")
    samples: Optional[list[dict[str, Any]]] = None
    if task_id:
        samples = db.load_all_load_test_samples(task_id)
    if samples is None:
        samples_path = report_dir / "samples.json"
        if samples_path.is_file():
            try:
                samples = json.loads(samples_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                samples = None
    if samples is None:
        return None
    for i, item in enumerate(samples):
        item.setdefault("seq", i)
    return render_load_test_report_html(data, task_id=task_id, inline_samples=samples)


def _load_samples_from_file(task_id: str) -> Optional[list[dict[str, Any]]]:
    """从 reports/<load_test_*>/samples.json 加载压测样本（数据库不可用时的兜底）"""
    report_file: Optional[str] = None
    task = db.get_load_test_task(task_id)
    if task:
        report_file = (task.get("result") or {}).get("report_file")
    if not report_file:
        data_file = Path("data") / "load_test_tasks.json"
        if data_file.exists():
            try:
                payload = json.loads(data_file.read_text(encoding="utf-8"))
                for item in payload:
                    if item.get("id") == task_id:
                        report_file = (item.get("result") or {}).get("report_file")
                        break
            except (OSError, ValueError):
                pass
    if not report_file:
        return None
    samples_path = app_state.report_dir / report_file / "samples.json"
    if not samples_path.is_file():
        return None
    try:
        samples = json.loads(samples_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    for i, s in enumerate(samples or []):
        s.setdefault("seq", i)
    return samples or []


def _sample_step_name(sample: dict[str, Any]) -> str:
    """取样本首个请求详情的步骤名（用于步骤关键词过滤）"""
    details = sample.get("request_details") or []
    if details:
        return str(details[0].get("step_name") or "-")
    return "-"


def _page_samples(
    samples: list[dict[str, Any]],
    page: int,
    page_size: int,
    success: Optional[str] = None,
    status_code: Optional[str] = None,
    min_latency: Optional[float] = None,
    step: Optional[str] = None,
    sort: Optional[str] = None,
    order: str = "asc",
) -> dict[str, Any]:
    """内存过滤 + 排序 + 分页（samples.json 兜底查询）"""
    items = samples
    if success in ("true", "false"):
        flag = success == "true"
        items = [s for s in items if bool(s.get("success")) == flag]
    if status_code:
        items = [s for s in items if str(s.get("status_code")) == status_code]
    if min_latency:
        items = [s for s in items if float(s.get("latency") or 0) >= min_latency]
    if step:
        kw = step.lower()
        items = [s for s in items if kw in _sample_step_name(s).lower()]
    if sort in ("seq", "elapsed_sec", "latency", "status_code", "success"):
        reverse = order.lower() != "asc"
        if sort == "seq":
            items = sorted(items, key=lambda s: int(s.get("seq") or 0), reverse=reverse)
        else:
            items = sorted(items, key=lambda s: s.get(sort) or 0, reverse=reverse)
    total = len(items)
    offset = (page - 1) * page_size
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": items[offset : offset + page_size],
    }


@router.get("/load-test-samples")
async def load_test_samples_page(
    task_id: str = Query(..., description="压测任务ID"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    success: Optional[str] = Query(None, description="筛选结果: true/false"),
    status_code: Optional[str] = Query(None, description="按状态码筛选"),
    min_latency: Optional[float] = Query(None, description="最小耗时(ms)"),
    step: Optional[str] = Query(None, description="步骤关键词"),
    sort: Optional[str] = Query(None, description="排序字段: seq/elapsed_sec/latency/status_code/success"),
    order: str = Query("asc", pattern="^(asc|desc)$"),
):
    """压测请求详情分页查询（数据库优先，samples.json 文件兜底）"""
    data = db.query_load_test_samples(
        task_id=task_id,
        page=page,
        page_size=page_size,
        success=(success == "true") if success in ("true", "false") else None,
        status_code=status_code,
        min_latency=min_latency,
        step=step,
        sort=sort,
        order=order,
    )
    if data is not None:
        return data
    samples = _load_samples_from_file(task_id)
    if samples is None:
        raise HTTPException(404, f"压测样本不存在: {task_id}")
    return _page_samples(
        samples,
        page,
        page_size,
        success=success,
        status_code=status_code,
        min_latency=min_latency,
        step=step,
        sort=sort,
        order=order,
    )


@router.get("/analysis")
async def report_analysis(
    file_name: str = Query(..., description="报告相对路径"),
    top_n: int = Query(10, ge=1, le=100),
):
    """返回压测报告的失败聚合、慢请求 Top N 和关键指标。"""
    report_file = _resolve_report_file(file_name)
    result_file = report_file.parent / "result.json"
    if not result_file.is_file():
        return {
            "file": file_name,
            "supported": False,
            "summary": {},
            "failed_requests": [],
            "slow_requests": [],
        }
    try:
        summary = json.loads(result_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise HTTPException(422, f"报告结果数据无效: {exc}") from exc
    samples = []
    samples_file = report_file.parent / "samples.json"
    if samples_file.is_file():
        try:
            samples = json.loads(samples_file.read_text(encoding="utf-8")) or []
        except (OSError, ValueError):
            samples = []

    def request_name(item: dict[str, Any]) -> str:
        details = item.get("request_details") or []
        if details:
            detail = details[0]
            return str(detail.get("step_name") or detail.get("request_url") or "-")
        return str(item.get("step_name") or item.get("url") or "-")

    failed = [item for item in samples if not item.get("success", False)]
    slow = sorted(samples, key=lambda item: float(item.get("latency") or 0), reverse=True)
    failed_groups: dict[str, int] = {}
    for item in failed:
        key = request_name(item)
        failed_groups[key] = failed_groups.get(key, 0) + 1
    return {
        "file": file_name,
        "supported": True,
        "summary": {
            "total_requests": summary.get("total_requests", len(samples)),
            "success_count": summary.get("success_count", 0),
            "failed_count": summary.get("failed_count", len(failed)),
            "success_rate": summary.get("success_rate", 0),
            "qps": summary.get("qps", 0),
            "latency": summary.get("latency", {}),
        },
        "failed_requests": [
            {"name": name, "count": count}
            for name, count in sorted(failed_groups.items(), key=lambda item: item[1], reverse=True)[:top_n]
        ],
        "slow_requests": [
            {
                "name": request_name(item),
                "latency": item.get("latency", 0),
                "status_code": item.get("status_code"),
                "success": bool(item.get("success")),
            }
            for item in slow[:top_n]
        ],
    }


@router.get("/trend")
async def report_trend(
    days: int = Query(30, ge=1, le=365),
):
    """Return daily report performance trend for the configured period."""
    cutoff = datetime.now().timestamp() - days * 86400
    grouped: dict[str, dict[str, float]] = {}
    report_dir = app_state.report_dir
    result_files = list(report_dir.rglob("result.json")) if report_dir.exists() else []
    for result_file in result_files:
        try:
            stat = result_file.stat()
            if stat.st_mtime < cutoff:
                continue
            data = json.loads(result_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        day = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d")
        point = grouped.setdefault(
            day,
            {"executions": 0, "requests": 0, "failed": 0, "success_rate": 0.0},
        )
        point["executions"] += 1
        point["requests"] += int(data.get("total_requests", 0) or 0)
        point["failed"] += int(data.get("failed_count", 0) or 0)
    points = []
    for day in sorted(grouped):
        point = grouped[day]
        total = point["requests"]
        point["success_rate"] = round(
            (total - point["failed"]) / total * 100, 1
        ) if total else 0
        points.append({"date": day, **point})
    return {"days": days, "points": points}


@router.get("/export/{file_name:path}")
async def export_report(
    file_name: str,
    format: str = Query("json", pattern="^(json|csv)$"),
):
    """导出报告分析数据。"""
    analysis = await report_analysis(file_name=file_name, top_n=100)
    if format == "json":
        return Response(
            content=json.dumps(analysis, ensure_ascii=False, indent=2),
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="report-analysis.json"'},
        )
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["category", "name", "count_or_latency", "status_code", "success"])
    for item in analysis["failed_requests"]:
        writer.writerow(["failed", item["name"], item["count"], "", False])
    for item in analysis["slow_requests"]:
        writer.writerow(["slow", item["name"], item["latency"], item.get("status_code", ""), item["success"]])
    return Response(
        content=output.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="report-analysis.csv"'},
    )


@router.post("/generate/{execution_id}")
async def generate_report(execution_id: str):
    """从执行结果生成 HTML 报告"""
    record = app_state.get_execution(execution_id)
    if not record:
        raise HTTPException(404, f"执行记录不存在: {execution_id}")

    if not record.result:
        raise HTTPException(400, "执行尚未完成或无结果")

    generator = HtmlReportGenerator(title=f"执行: {record.case_file}")

    for case_data in record.result.get("cases", []):
        case_result = TestCaseResult.model_validate(case_data)
        generator.add_result(case_result)

    report_name = f"report_{execution_id}.html"
    output_path = app_state.report_dir / report_name
    generator.generate(output_path)

    stat = output_path.stat()
    db.save_report({
        "file": report_name,
        "kind": "execution",
        "execution_id": execution_id,
        "size": stat.st_size,
        "modified_at": _to_iso_datetime(stat.st_mtime),
    })

    return {"message": "报告生成成功", "file": report_name, "path": str(output_path)}


@router.delete("/{file_name:path}")
async def delete_report(file_name: str):
    """删除报告（数据库软删除，物理文件保留以便恢复；数据库不可用时物理删除文件）"""
    try:
        report_file = resolve_child_path(app_state.report_dir, file_name, allow_directory=True)
    except UnsafePathError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not report_file.exists():
        raise HTTPException(404, f"报告不存在: {file_name}")

    if db.delete_report(file_name):
        # 数据库软删除成功，保留物理文件以便恢复
        return {"message": "删除成功"}

    # 数据库不可用（回退 JSON 存储）：物理删除文件
    report_file.unlink(missing_ok=True)
    return {"message": "删除成功"}


@router.get("/summary")
async def execution_summary():
    """执行结果汇总统计"""
    records = app_state.list_executions(limit=1000)

    total_executions = len(records)
    completed = [r for r in records if r["status"] == "completed"]
    failed_records = [r for r in records if r["status"] == "failed"]

    total_cases = 0
    passed_cases = 0
    failed_cases = 0
    for r in records:
        if r.get("result"):
            total_cases += r["result"].get("total", 0)
            passed_cases += r["result"].get("passed", 0)
            failed_cases += r["result"].get("failed", 0)

    return {
        "total_executions": total_executions,
        "completed": len(completed),
        "failed": len(failed_records),
        "total_cases": total_cases,
        "passed_cases": passed_cases,
        "failed_cases": failed_cases,
        "pass_rate": round(passed_cases / total_cases * 100, 1) if total_cases else 0,
    }
