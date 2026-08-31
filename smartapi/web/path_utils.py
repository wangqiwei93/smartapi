"""文件路径安全工具。"""

from __future__ import annotations

from pathlib import Path


class UnsafePathError(ValueError):
    """请求路径试图越过受限根目录。"""


def resolve_child_path(base: Path, relative_path: str, *, allow_directory: bool = False) -> Path:
    """将用户提供的相对路径解析到 base 内。"""
    value = (relative_path or "").strip()
    if not value:
        raise UnsafePathError("路径不能为空")
    if Path(value).is_absolute():
        raise UnsafePathError("不允许使用绝对路径")

    root = base.resolve()
    target = (root / value).resolve()
    if target != root and root not in target.parents:
        raise UnsafePathError("非法路径，禁止越界访问")
    if not allow_directory and target.name in ("", ".", ".."):
        raise UnsafePathError("非法文件路径")
    return target


def validate_filename(filename: str) -> str:
    """校验上传文件名，返回规范化后的文件名。"""
    value = (filename or "").replace("\\", "/").strip()
    path = Path(value)
    if not value or path.name != value or value in (".", ".."):
        raise UnsafePathError("文件名不合法")
    return value
