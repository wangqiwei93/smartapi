from pathlib import Path

import pytest
from fastapi import HTTPException

from smartapi.web.routers.execution import _relative_case_path
from smartapi.web.routers.execution import _run_batch_background
from smartapi.web.state import app_state


def test_relative_case_path_supports_absolute_cached_files(tmp_path: Path, monkeypatch):
    testcase_root = tmp_path / "testcases"
    case_file = testcase_root / "testkit_api" / "profile-flow.yaml"
    case_file.parent.mkdir(parents=True)
    case_file.write_text("name: profile-flow\n", encoding="utf-8")
    monkeypatch.setattr(app_state, "testcase_dir", testcase_root)

    assert _relative_case_path(case_file) == "testkit_api/profile-flow.yaml"


def test_relative_case_path_rejects_files_outside_testcase_root(
    tmp_path: Path, monkeypatch
):
    testcase_root = tmp_path / "testcases"
    outside_file = tmp_path / "outside.yaml"
    outside_file.write_text("name: outside\n", encoding="utf-8")
    monkeypatch.setattr(app_state, "testcase_dir", testcase_root)

    with pytest.raises(HTTPException) as exc_info:
        _relative_case_path(outside_file)

    assert exc_info.value.status_code == 400


def test_batch_background_uses_requested_worker_limit(monkeypatch):
    calls = []

    def fake_execute(*item):
        calls.append(item[0])

    monkeypatch.setattr(
        "smartapi.web.routers.execution._execute_case_background",
        fake_execute,
    )
    _run_batch_background(
        [
            ("one", "one.yaml", None, None, 30, {}),
            ("two", "two.yaml", None, None, 30, {}),
        ],
        concurrency=2,
    )

    assert sorted(calls) == ["one", "two"]
