from pathlib import Path

import pytest

from smartapi.web.path_utils import UnsafePathError, resolve_child_path, validate_filename


def test_resolve_child_path_rejects_parent_traversal(tmp_path: Path):
    with pytest.raises(UnsafePathError):
        resolve_child_path(tmp_path, "../outside.yaml")


def test_resolve_child_path_accepts_nested_file(tmp_path: Path):
    target = resolve_child_path(tmp_path, "team/case.yaml")
    assert target == (tmp_path / "team" / "case.yaml").resolve()


def test_validate_filename_rejects_path_components():
    with pytest.raises(UnsafePathError):
        validate_filename("../case.yaml")


def test_validate_filename_accepts_plain_filename():
    assert validate_filename("case.yaml") == "case.yaml"
