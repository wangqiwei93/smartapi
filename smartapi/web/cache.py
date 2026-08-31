"""用例文件发现与解析结果缓存，避免接口重复扫描目录、重复解析 YAML。

设计要点：
- discover(): 仅按扩展名扫描目录（rglob），开销极小，每次实时执行
- get_items(): 解析单个文件为精简用例列表，基于 mtime + size 做增量缓存，
  文件内容变化时自动重建，删除的文件在下次 discover() 时自动清理
- 因此创建/修改/删除用例后无需手动失效缓存
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from smartapi.core.parser import TestCaseParser

_CASE_EXTS = (".yaml", ".yml", ".json")


class CaseFileCache:
    """线程安全的用例文件解析缓存"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # 绝对路径 -> (mtime, size, case_items)
        self._items: dict[str, tuple[float, int, list[dict]]] = {}

    def discover(self, base: Path) -> list[Path]:
        """扫描目录下的 yaml/yml/json 文件（不解析内容）"""
        files: list[Path] = []
        for ext in _CASE_EXTS:
            try:
                files.extend(base.rglob(f"*{ext}"))
            except OSError:
                continue
        files = sorted(set(files))

        # 清理已被删除文件的缓存，避免内存残留
        current = {str(f) for f in files}
        with self._lock:
            stale = [k for k in self._items if k not in current]
            for k in stale:
                self._items.pop(k, None)
        return files

    def get_items(self, path: Path, rel_path: str) -> list[dict]:
        """返回文件的精简用例列表（空列表 = 非用例文件）。

        文件 mtime/size 未变化时直接命中缓存，否则重新解析。
        """
        try:
            st = path.stat()
        except OSError:
            return []
        key = str(path)
        with self._lock:
            cached = self._items.get(key)
            if cached is not None and cached[0] == st.st_mtime and cached[1] == st.st_size:
                return cached[2]

        items = self._parse_file(path, rel_path)
        with self._lock:
            self._items[key] = (st.st_mtime, st.st_size, items)
        return items

    def list_case_files(self, base: Path) -> list[tuple[Path, str]]:
        """返回目录下所有有效用例文件 [(绝对路径, 相对路径)]，解析结果走缓存"""
        result: list[tuple[Path, str]] = []
        for f in self.discover(base):
            try:
                rel = str(f.relative_to(base)).replace("\\", "/")
            except ValueError:
                continue
            if self.get_items(f, rel):
                result.append((f, rel))
        return result

    @staticmethod
    def _parse_file(path: Path, rel_path: str) -> list[dict]:
        """解析单个文件为精简用例列表"""
        try:
            data = TestCaseParser.load_file(path)
        except Exception:
            return []

        directory = str(Path(rel_path).parent).replace("\\", "/")
        filename = Path(rel_path).name
        items: list[dict] = []
        try:
            if "test_cases" in data:
                suite = TestCaseParser.parse_test_suite(data)
                for tc in suite.test_cases:
                    items.append({
                        "file": rel_path,
                        "directory": directory,
                        "filename": filename,
                        "name": tc.name,
                        "description": tc.description,
                        "tags": tc.tags,
                        "priority": tc.priority,
                        "steps_count": len(tc.steps),
                        "type": "suite_case",
                    })
            elif "steps" in data:
                tc = TestCaseParser.parse_test_case(data)
                items.append({
                    "file": rel_path,
                    "directory": directory,
                    "filename": filename,
                    "name": tc.name,
                    "description": tc.description,
                    "tags": tc.tags,
                    "priority": tc.priority,
                    "steps_count": len(tc.steps),
                    "type": "single_case",
                })
        except Exception:
            return []
        return items
