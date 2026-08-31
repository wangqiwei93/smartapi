"""用例管理 API"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, UploadFile, File, Query
from pydantic import BaseModel

from smartapi.core.parser import TestCaseParser, ParserError
from smartapi.web.state import app_state
from smartapi.web.path_utils import UnsafePathError, resolve_child_path, validate_filename

router = APIRouter()


class CaseCreateRequest(BaseModel):
    filename: str
    content: str  # YAML 内容


class CaseUpdateRequest(BaseModel):
    content: str


class CaseValidateRequest(BaseModel):
    content: str


@router.get("")
async def list_cases(
    tags: Optional[str] = Query(None, description="按标签筛选(逗号分隔)"),
    priority: Optional[str] = Query(None, description="按优先级筛选"),
    directory: Optional[str] = Query(None, description="按目录筛选(相对 testcase_dir 的路径，支持多级如 testkit_api)"),
    filename: Optional[str] = Query(None, description="按文件名筛选(模糊匹配，如 xxx.yaml)"),
):
    """列出所有测试用例"""
    base = app_state.testcase_dir
    try:
        files = app_state.case_cache.discover(base)
    except Exception:
        files = []

    filter_tags = set()
    if tags:
        filter_tags = {t.strip() for t in tags.split(",")}

    directory = (directory or "").strip("/\\").lower()
    filename = (filename or "").lower()

    cases = []
    for f in files:
        try:
            rel_path = str(f.relative_to(base)).replace("\\", "/")
        except ValueError:
            continue
        rel_lower = rel_path.lower()
        if directory and not rel_lower.startswith(directory + "/"):
            continue
        if filename and filename not in rel_lower:
            continue
        for item in app_state.case_cache.get_items(f, rel_path):
            if filter_tags and not filter_tags.intersection(set(item["tags"])):
                continue
            if priority and item["priority"] != priority:
                continue
            cases.append(item)

    return {"total": len(cases), "cases": cases}


class FolderCreateRequest(BaseModel):
    path: str  # 相对 testcases 的目录路径，如 "project-a/sub"


def _safe_resolve(base: Path, rel: str) -> Path:
    """将相对路径安全解析到 base 内，防止目录穿越"""
    try:
        return resolve_child_path(base, rel, allow_directory=True)
    except UnsafePathError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/tree")
async def get_case_tree():
    """获取用例目录完整树（含空目录与所有 yaml/yml/json 文件）"""
    base = app_state.testcase_dir
    dirs: list[str] = []
    files: list[str] = []
    for root, dirnames, filenames in os.walk(base):
        root_rel = str(Path(root).relative_to(base)).replace("\\", "/")
        for d in sorted(dirnames):
            d_rel = f"{root_rel}/{d}" if root_rel != "." else d
            dirs.append(d_rel)
        for f in sorted(filenames):
            if f.endswith((".yaml", ".yml", ".json")):
                f_rel = f"{root_rel}/{f}" if root_rel != "." else f
                files.append(f_rel)
    dirs.sort(key=lambda d: (d.count("/"), d))
    files.sort()
    return {"total_dirs": len(dirs), "total_files": len(files), "dirs": dirs, "files": files}


@router.post("/folder")
async def create_folder(req: FolderCreateRequest):
    """创建用例目录（支持多级，如 project-a/sub）"""
    rel = req.path.strip().strip("/\\")
    if not rel:
        raise HTTPException(400, "目录路径不能为空")
    if rel.endswith("."):
        raise HTTPException(400, "目录路径不合法")

    base = app_state.testcase_dir
    target = _safe_resolve(base, rel)
    if target.exists():
        if target.is_dir():
            raise HTTPException(409, f"目录已存在: {rel}")
        raise HTTPException(409, f"路径已被文件占用: {rel}")

    target.mkdir(parents=True, exist_ok=True)
    return {"message": "目录创建成功", "path": rel}


@router.get("/directories")
async def list_directories():
    """获取测试用例目录列表（含根目录下所有含用例文件的子目录）"""
    base = app_state.testcase_dir
    try:
        files = app_state.case_cache.discover(base)
    except Exception:
        files = []

    dirs = set()
    for f in files:
        try:
            rel = f.relative_to(base)
            parent = str(rel.parent)
            if parent == ".":
                continue
            # 仅统计含用例文件的目录（解析结果走缓存）
            if not app_state.case_cache.get_items(f, str(rel).replace("\\", "/")):
                continue
            dirs.add(parent.replace("\\", "/"))
        except ValueError:
            continue

    result = sorted(dirs, key=lambda d: (d.count("/"), d))
    return {"total": len(result), "directories": result}


@router.get("/{file_path:path}")
async def get_case(file_path: str):
    """获取用例详情"""
    full_path = _safe_resolve(app_state.testcase_dir, file_path)
    if not full_path.exists():
        raise HTTPException(404, f"用例文件不存在: {file_path}")

    content = full_path.read_text(encoding="utf-8")
    try:
        data = TestCaseParser.load_file(full_path)
        if "test_cases" in data:
            parsed = TestCaseParser.parse_test_suite(data)
        elif "steps" in data:
            parsed = TestCaseParser.parse_test_case(data)
        else:
            parsed = None
    except ParserError as e:
        return {"file": file_path, "content": content, "valid": False, "error": str(e)}

    return {
        "file": file_path,
        "content": content,
        "valid": True,
        "parsed": parsed.model_dump() if parsed else None,
    }


@router.post("")
async def create_case(req: CaseCreateRequest):
    """创建测试用例"""
    file_path = _safe_resolve(app_state.testcase_dir, req.filename)
    if file_path.exists():
        raise HTTPException(409, f"文件已存在: {req.filename}")

    # 校验
    is_valid, result = TestCaseParser.validate_yaml_string(req.content)
    if not is_valid:
        raise HTTPException(422, f"用例格式错误: {result}")

    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(req.content, encoding="utf-8")

    return {"message": "创建成功", "file": req.filename}


@router.put("/{file_path:path}")
async def update_case(file_path: str, req: CaseUpdateRequest):
    """更新测试用例"""
    full_path = _safe_resolve(app_state.testcase_dir, file_path)
    if not full_path.exists():
        raise HTTPException(404, f"用例文件不存在: {file_path}")

    is_valid, result = TestCaseParser.validate_yaml_string(req.content)
    if not is_valid:
        raise HTTPException(422, f"用例格式错误: {result}")

    full_path.write_text(req.content, encoding="utf-8")
    return {"message": "更新成功", "file": file_path}


@router.delete("/{file_path:path}")
async def delete_case(file_path: str):
    """删除测试用例"""
    full_path = _safe_resolve(app_state.testcase_dir, file_path)
    if not full_path.exists():
        raise HTTPException(404, f"用例文件不存在: {file_path}")

    full_path.unlink()
    return {"message": "删除成功", "file": file_path}


@router.post("/validate")
async def validate_case(req: CaseValidateRequest):
    """校验用例格式"""
    is_valid, result = TestCaseParser.validate_yaml_string(req.content)
    if is_valid:
        case = result
        referenced = sorted(set(re.findall(r"\$\{([^{}]+)\}|\{\{([^{}]+)\}\}", req.content)))
        referenced_names = sorted({left or right for left, right in referenced})
        available = set(case.variables.keys())
        for step in case.steps:
            available.update(step.variables.keys())
        builtins = {"timestamp", "uuid", "random_int", "random_phone", "random_email", "random_name", "now"}
        warnings = []
        for step in case.steps:
            if not step.asserts:
                warnings.append(f"步骤「{step.name}」未配置断言")
        missing = [
            name for name in referenced_names
            if name.split("(", 1)[0] not in builtins and name not in available
        ]
        return {
            "valid": True,
            "name": case.name,
            "steps_count": len(case.steps),
            "tags": case.tags,
            "variables": sorted(available),
            "referenced_variables": referenced_names,
            "missing_variables": missing,
            "warnings": warnings,
        }
    return {"valid": False, "error": str(result)}


@router.post("/upload")
async def upload_case(file: UploadFile = File(...)):
    """上传用例文件"""
    if not file.filename:
        raise HTTPException(400, "缺少文件名")

    try:
        safe_name = validate_filename(file.filename)
    except UnsafePathError as exc:
        raise HTTPException(400, str(exc)) from exc
    suffix = Path(safe_name).suffix.lower()
    if suffix not in (".yaml", ".yml", ".json"):
        raise HTTPException(400, "仅支持 .yaml/.yml/.json 文件")

    content = await file.read()
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HTTPException(400, "文件必须使用 UTF-8 编码") from exc

    is_valid, result = TestCaseParser.validate_yaml_string(text)
    if not is_valid:
        raise HTTPException(422, f"用例格式错误: {result}")

    dest = _safe_resolve(app_state.testcase_dir, safe_name)
    dest.write_text(text, encoding="utf-8")

    return {"message": "上传成功", "file": file.filename}
