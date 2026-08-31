"""操作日志查询 API"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from smartapi.web import operation_log

router = APIRouter()


@router.get("/logs")
async def list_logs(
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(50, ge=1, le=200, description="每页数量"),
    action: Optional[str] = Query(None, description="按动作名模糊筛选"),
    status: Optional[int] = Query(None, ge=100, le=599, description="按响应状态码筛选"),
    keyword: Optional[str] = Query(None, description="目标/详情/操作人关键字"),
):
    """分页查询操作日志（最新在前）"""
    try:
        return operation_log.query(
            page=page, page_size=page_size, action=action, status=status, keyword=keyword
        )
    except OSError as e:
        raise HTTPException(500, f"读取操作日志失败: {e}") from e


@router.get("/logs/stats")
async def logs_stats():
    """操作日志统计"""
    try:
        return operation_log.stats()
    except OSError as e:
        raise HTTPException(500, f"读取操作日志失败: {e}") from e


@router.delete("/logs")
async def clear_logs():
    """清空操作日志"""
    try:
        count = operation_log.clear()
    except OSError as e:
        raise HTTPException(500, f"清空操作日志失败: {e}") from e
    return {"deleted": count}
