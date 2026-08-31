"""文档查看 API - 提供 doc/ 目录下的 Markdown 文档（操作手册等）"""

from __future__ import annotations

import re
from pathlib import Path

from fastapi import APIRouter, HTTPException

router = APIRouter()

# doc 目录相对项目根的位置：smartapi/web/routers/docs.py -> ../../../
DOC_DIR = Path(__file__).resolve().parent.parent.parent.parent / "doc"


def _is_markdown(p: Path) -> bool:
    return p.is_file() and p.suffix.lower() == ".md"


def _extract_title(content: str, fallback: str) -> str:
    """从 markdown 首个一级标题提取文档名"""
    m = re.search(r"^#\s+(.+?)\s*$", content, flags=re.MULTILINE)
    return m.group(1).strip() if m else fallback


@router.get("/docs")
async def list_docs():
    """列出 doc/ 目录下的所有 Markdown 文档"""
    if not DOC_DIR.is_dir():
        return {"items": []}
    items = []
    for p in sorted(DOC_DIR.iterdir(), key=lambda x: x.name):
        if not _is_markdown(p):
            continue
        try:
            content = p.read_text(encoding="utf-8")
        except OSError:
            continue
        items.append(
            {
                "filename": p.name,
                "title": _extract_title(content, p.stem),
                "size": p.stat().st_size,
            }
        )
    return {"items": items}


@router.get("/docs/{filename}")
async def get_doc(filename: str):
    """返回指定文档的 Markdown 内容"""
    # 防目录穿越：仅允许文件名（不含路径分隔符）
    if "/" in filename or "\\" in filename or ".." in filename:
        raise HTTPException(400, "非法的文档名称")
    target = DOC_DIR / filename
    if not _is_markdown(target):
        raise HTTPException(404, f"文档不存在: {filename}")
    try:
        content = target.read_text(encoding="utf-8")
    except OSError as e:
        raise HTTPException(500, f"读取文档失败: {e}") from e
    return {"filename": filename, "title": _extract_title(content, filename), "content": content}
