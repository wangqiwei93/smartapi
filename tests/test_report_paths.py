from pathlib import Path

from fastapi.testclient import TestClient

from smartapi.web.app import create_app
from smartapi.web.routers.reports import _normalize_report_reference, report_analysis


def test_normalize_report_reference_accepts_relative_and_api_paths():
    assert _normalize_report_reference("load_test_20260827_174701/report.html") == (
        "load_test_20260827_174701/report.html"
    )
    assert _normalize_report_reference(
        "/api/v1/api/v1/reports/view/load_test_20260827_174701/report.html"
    ) == "load_test_20260827_174701/report.html"


def test_duplicated_api_prefix_still_returns_report_html():
    app = create_app()
    with TestClient(app) as client:
        login = client.post(
            "/api/v1/auth/login",
            json={"username": "admin", "password": "admin123"},
        )
        assert login.status_code == 200
        response = client.get(
            "/api/v1/api/v1/reports/view/load_test_20260827_174701/report.html",
            headers={"Authorization": f"Bearer {login.json()['token']}"},
        )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "<title>" in response.text
    assert "测试报告" not in response.text[:200]
    assert _normalize_report_reference(
        "reports/view/load_test_20260827_174701/report.html"
    ) == "load_test_20260827_174701/report.html"


def test_report_analysis_returns_failed_and_slow_requests(tmp_path, monkeypatch):
    report_dir = tmp_path / "reports"
    report_dir.mkdir()
    report_file = report_dir / "run" / "report.html"
    report_file.parent.mkdir()
    report_file.write_text("<html></html>", encoding="utf-8")
    (report_file.parent / "result.json").write_text(
        '{"total_requests": 3, "success_count": 2, "failed_count": 1, '
        '"success_rate": 66.7, "latency": {"p95": 300}}',
        encoding="utf-8",
    )
    (report_file.parent / "samples.json").write_text(
        '[{"success": true, "latency": 100, "status_code": 200}, '
        '{"success": false, "latency": 300, "status_code": 500}, '
        '{"success": true, "latency": 200, "status_code": 200}]',
        encoding="utf-8",
    )
    from smartapi.web.state import app_state

    monkeypatch.setattr(app_state, "report_dir", report_dir)
    import asyncio

    result = asyncio.run(report_analysis("run/report.html", top_n=10))
    assert result["summary"]["failed_count"] == 1
    assert result["failed_requests"][0]["count"] == 1
    assert result["slow_requests"][0]["latency"] == 300


def test_list_reports_fallback_discovers_nested_load_test_reports(tmp_path, monkeypatch):
    from smartapi.web import db
    from smartapi.web.state import app_state

    report_dir = tmp_path / "reports"
    report_file = report_dir / "load_test_20260828_100000" / "report.html"
    report_file.parent.mkdir(parents=True)
    report_file.write_text("<html></html>", encoding="utf-8")
    monkeypatch.setattr(app_state, "report_dir", report_dir)
    monkeypatch.setattr(db, "list_reports", lambda: None)
    monkeypatch.setattr(db, "query_reports_page", lambda **kwargs: None)

    import asyncio
    from smartapi.web.routers.reports import list_reports

    result = asyncio.run(list_reports(keyword=None, kind=None, status=None))
    assert result["total"] == 1
    assert result["reports"][0]["file"] == "load_test_20260828_100000/report.html"
    assert result["reports"][0]["kind"] == "load_test"


def test_report_trend_groups_recent_result_files(tmp_path, monkeypatch):
    from smartapi.web.state import app_state
    from smartapi.web.routers.reports import report_trend

    report_dir = tmp_path / "reports"
    result_dir = report_dir / "load_test_20260828_100000"
    result_dir.mkdir(parents=True)
    (result_dir / "result.json").write_text(
        '{"total_requests": 10, "failed_count": 2}', encoding="utf-8"
    )
    monkeypatch.setattr(app_state, "report_dir", report_dir)

    import asyncio

    result = asyncio.run(report_trend(days=30))
    assert result["points"][0]["requests"] == 10
    assert result["points"][0]["failed"] == 2
    assert result["points"][0]["success_rate"] == 80.0
