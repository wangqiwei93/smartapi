"""接口压测请求详情收集集成测试"""

import json
from unittest.mock import MagicMock, patch

import pytest

from smartapi.core.load_test import (
    LoadTestConfig,
    LoadTestResult,
    Sample,
    _render_html_report,
    run_load_test,
)
from smartapi.core.models import AssertResult, StepResult, TestCaseResult
from smartapi.core.request_detail import (
    CaptureConfig,
    RequestDetail,
)


def _make_case_result(success: bool = True) -> TestCaseResult:
    """构造含 2 个步骤的用例结果"""
    step1 = StepResult(
        step_name="登录",
        success=True,
        status_code=200,
        request_method="POST",
        request_url="https://api.example.com/login",
        request_headers={"Authorization": "Bearer xxx", "Content-Type": "application/json"},
        request_body={"username": "admin", "password": "secret"},
        response_headers={"Content-Type": "application/json"},
        response_body={"token": "abc123"},
        assert_results=[AssertResult(target="status_code", operator="eq", expected=200, actual=200, passed=True)],
    )
    step2 = StepResult(
        step_name="查询",
        success=success,
        status_code=200 if success else 500,
        request_method="GET",
        request_url="https://api.example.com/query",
        request_headers={"Authorization": "Bearer xxx"},
        response_body={"code": 0} if success else {"error": "internal"},
    )
    return TestCaseResult(
        case_name="测试用例",
        success=success,
        total_steps=2,
        passed_steps=2 if success else 1,
        failed_steps=0 if success else 1,
        step_results=[step1, step2],
    )


def _make_mock_executor(success: bool = True):
    """创建 mock executor，execute_test_case 返回预设结果"""
    executor = MagicMock()
    executor.execute_test_case.return_value = _make_case_result(success)
    executor.close = MagicMock()
    return executor


# ================================================================
# 端到端采集测试
# ================================================================


class TestRunLoadTestCapture:
    """run_load_test 端到端采集测试"""

    def test_capture_full_all_samples_have_details(self, tmp_path):
        case_file = tmp_path / "test.yaml"
        case_file.write_text(
            "name: 测试\nsteps:\n  - name: 步骤1\n    request:\n      method: GET\n      url: http://example.com\n",
            encoding="utf-8",
        )
        config = LoadTestConfig(
            case_file=str(case_file),
            total_requests=5,
            concurrency=1,
            capture=CaptureConfig(capture_mode="full"),
        )
        mock_executor = _make_mock_executor(success=True)
        with patch("smartapi.core.load_test.TestExecutor", return_value=mock_executor):
            result = run_load_test(config)
        assert len(result.samples) == 5
        for sample in result.samples:
            assert sample.request_details is not None
            assert len(sample.request_details) == 2

    def test_capture_none_no_details(self, tmp_path):
        case_file = tmp_path / "test.yaml"
        case_file.write_text(
            "name: 测试\nsteps:\n  - name: 步骤1\n    request:\n      method: GET\n      url: http://example.com\n",
            encoding="utf-8",
        )
        config = LoadTestConfig(
            case_file=str(case_file),
            total_requests=3,
            concurrency=1,
            capture=CaptureConfig(capture_mode="none"),
        )
        mock_executor = _make_mock_executor(success=True)
        with patch("smartapi.core.load_test.TestExecutor", return_value=mock_executor):
            result = run_load_test(config)
        for sample in result.samples:
            assert sample.request_details is None

    def test_capture_failed_only_only_failed_have_details(self, tmp_path):
        case_file = tmp_path / "test.yaml"
        case_file.write_text(
            "name: 测试\nsteps:\n  - name: 步骤1\n    request:\n      method: GET\n      url: http://example.com\n",
            encoding="utf-8",
        )
        config = LoadTestConfig(
            case_file=str(case_file),
            total_requests=5,
            concurrency=1,
            capture=CaptureConfig(capture_mode="failed_only"),
        )
        mock_executor = _make_mock_executor(success=False)
        with patch("smartapi.core.load_test.TestExecutor", return_value=mock_executor):
            result = run_load_test(config)
        for sample in result.samples:
            assert sample.success is False
            assert sample.request_details is not None

    def test_capture_default_is_failed_only(self, tmp_path):
        case_file = tmp_path / "test.yaml"
        case_file.write_text(
            "name: 测试\nsteps:\n  - name: 步骤1\n    request:\n      method: GET\n      url: http://example.com\n",
            encoding="utf-8",
        )
        config = LoadTestConfig(case_file=str(case_file), total_requests=3, concurrency=1)
        assert config.capture.capture_mode == "failed_only"
        mock_executor = _make_mock_executor(success=True)
        with patch("smartapi.core.load_test.TestExecutor", return_value=mock_executor):
            result = run_load_test(config)
        for sample in result.samples:
            assert sample.request_details is None


# ================================================================
# HTML 报告渲染测试
# ================================================================


class TestHtmlReportRender:
    """HTML 报告渲染测试"""

    def _make_result_with_details(self) -> LoadTestResult:
        config = LoadTestConfig(case_file="test.yaml", duration=1, capture=CaptureConfig(capture_mode="full"))
        result = LoadTestResult(config)
        detail = RequestDetail(
            step_index=0,
            step_name="登录",
            request_method="POST",
            request_url="https://api.example.com/login",
            request_headers={"Authorization": "***"},
            request_body={"password": "***"},
            status_code=200,
            response_headers={"Content-Type": "application/json"},
            response_body={"token": "abc"},
        )
        result.add_sample(Sample(elapsed_sec=0.01, latency=10.0, success=True, status_code=200, request_details=[detail]))
        result.add_sample(Sample(elapsed_sec=0.02, latency=20.0, success=False, status_code=500, error="timeout"))
        return result

    def test_html_contains_request_details_script(self):
        result = self._make_result_with_details()
        html = _render_html_report(result)
        assert "window.__REQUEST_DETAILS__" in html
        assert "window.__CAPTURE_CONFIG__" in html

    def test_html_contains_panel(self):
        result = self._make_result_with_details()
        html = _render_html_report(result)
        assert 'id="request-details-panel"' in html
        assert 'id="details-table"' in html
        assert 'id="details-tbody"' in html
        assert 'id="details-pager"' in html

    def test_html_contains_filter_controls(self):
        result = self._make_result_with_details()
        html = _render_html_report(result)
        assert 'id="filter-result"' in html
        assert 'id="filter-status"' in html
        assert 'id="filter-step"' in html
        assert 'id="filter-latency"' in html

    def test_html_contains_empty_state(self):
        result = self._make_result_with_details()
        html = _render_html_report(result)
        assert 'id="details-empty"' in html
        assert "本次压测未采集请求详情" in html

    def test_html_samples_json_is_valid(self):
        result = self._make_result_with_details()
        html = _render_html_report(result)
        start = html.find("window.__REQUEST_DETAILS__ = ") + len("window.__REQUEST_DETAILS__ = ")
        end = html.find(";</script>", start)
        samples_json = html[start:end]
        samples = json.loads(samples_json)
        assert len(samples) == 2
        assert samples[0]["success"] is True
        assert samples[1]["success"] is False

    def test_html_no_details_empty_array(self):
        config = LoadTestConfig(case_file="test.yaml", duration=1, capture=CaptureConfig(capture_mode="none"))
        result = LoadTestResult(config)
        result.add_sample(Sample(elapsed_sec=0.01, latency=10.0, success=True, status_code=200))
        html = _render_html_report(result)
        start = html.find("window.__REQUEST_DETAILS__ = ") + len("window.__REQUEST_DETAILS__ = ")
        end = html.find(";</script>", start)
        samples = json.loads(html[start:end])
        assert len(samples) == 1
        assert "request_details" not in samples[0]


# ================================================================
# 向后兼容验证
# ================================================================


class TestBackwardCompatibility:
    """向后兼容验证"""

    def test_default_config_is_failed_only(self):
        config = LoadTestConfig(case_file="test.yaml", duration=1)
        assert config.capture.capture_mode == "failed_only"

    def test_to_dict_preserves_top_level_fields(self):
        config = LoadTestConfig(case_file="test.yaml", duration=1)
        result = LoadTestResult(config)
        result.add_sample(Sample(elapsed_sec=0.01, latency=10.0, success=True, status_code=200))
        data = result.to_dict()
        assert "config" in data
        assert "started_at" in data
        assert "duration" in data
        assert "total_requests" in data
        assert "success_count" in data
        assert "failed_count" in data
        assert "success_rate" in data
        assert "qps" in data
        assert "latency" in data
        assert "status_codes" in data
        assert "per_second" in data
        assert "samples" in data

    def test_sample_without_details_backward_compatible(self):
        sample = Sample(elapsed_sec=0.01, latency=10.0, success=True, status_code=200)
        assert sample.request_details is None

    def test_load_test_config_without_capture(self):
        config = LoadTestConfig(case_file="test.yaml", duration=1)
        config.validate()
        assert config.capture.capture_mode == "failed_only"

    def test_invalid_capture_raises_in_validate(self):
        with pytest.raises(ValueError, match="采样率"):
            config = LoadTestConfig(
                case_file="test.yaml",
                duration=1,
                capture=CaptureConfig(capture_mode="sample", sample_rate=1.5),
            )
            config.validate()