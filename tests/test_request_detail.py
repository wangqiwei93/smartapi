"""请求详情采集与脱敏模块单元测试"""

import pytest

from smartapi.core.models import AssertResult, StepResult, TestCaseResult
from smartapi.core.request_detail import (
    CaptureConfig,
    MaskingService,
    RequestDetail,
    RequestDetailCollector,
)


# ================================================================
# CaptureConfig 校验测试
# ================================================================


class TestCaptureConfig:
    """采集配置模型测试"""

    def test_default_values(self):
        cfg = CaptureConfig()
        assert cfg.capture_mode == "failed_only"
        assert cfg.sample_rate == 0.1
        assert cfg.page_size == 100
        assert cfg.max_body_length == 1048576
        assert "Authorization" in cfg.mask_fields
        assert "Cookie" in cfg.mask_fields
        assert "password" in cfg.mask_fields
        assert len(cfg.mask_fields) == 7

    def test_validate_capture_valid(self):
        cfg = CaptureConfig(capture_mode="full", sample_rate=0.5, page_size=50, max_body_length=2048)
        cfg.validate_capture()

    def test_validate_capture_default_no_raise(self):
        cfg = CaptureConfig()
        cfg.validate_capture()

    def test_invalid_sample_rate_too_high(self):
        cfg = CaptureConfig(sample_rate=1.5)
        with pytest.raises(ValueError, match="采样率"):
            cfg.validate_capture()

    def test_invalid_sample_rate_negative(self):
        cfg = CaptureConfig(sample_rate=-0.1)
        with pytest.raises(ValueError, match="采样率"):
            cfg.validate_capture()

    def test_invalid_page_size_zero(self):
        cfg = CaptureConfig(page_size=0)
        with pytest.raises(ValueError, match="单页条数"):
            cfg.validate_capture()

    def test_invalid_max_body_length_zero(self):
        cfg = CaptureConfig(max_body_length=0)
        with pytest.raises(ValueError, match="体长上限"):
            cfg.validate_capture()


# ================================================================
# MaskingService 脱敏测试
# ================================================================


class TestMaskingService:
    """脱敏服务测试"""

    def test_mask_headers_authorization(self):
        ms = MaskingService(["Authorization", "Cookie"], 1024)
        result = ms.mask_headers({"Authorization": "Bearer xxx", "Content-Type": "application/json"})
        assert result["Authorization"] == "***"
        assert result["Content-Type"] == "application/json"

    def test_mask_headers_case_insensitive(self):
        ms = MaskingService(["Authorization"], 1024)
        result = ms.mask_headers({"authorization": "xxx", "AUTHORIZATION": "yyy"})
        assert result["authorization"] == "***"
        assert result["AUTHORIZATION"] == "***"

    def test_mask_headers_empty(self):
        ms = MaskingService(["Authorization"], 1024)
        assert ms.mask_headers({}) == {}

    def test_mask_body_dict_nested(self):
        ms = MaskingService(["password", "token"], 1024)
        result = ms.mask_body({"user": {"password": "abc", "name": "张三"}})
        assert result["user"]["password"] == "***"
        assert result["user"]["name"] == "张三"

    def test_mask_body_list(self):
        ms = MaskingService(["token"], 1024)
        result = ms.mask_body([{"token": "x"}, {"ok": "y"}])
        assert result[0]["token"] == "***"
        assert result[1]["ok"] == "y"

    def test_mask_body_enc_format(self):
        ms = MaskingService([], 1024)
        assert ms.mask_body("ENC(abcdef)") == "***"

    def test_mask_body_long_base64(self):
        ms = MaskingService([], 1024)
        assert ms.mask_body("A" * 128) == "***"
        assert ms.mask_body("A" * 127) == "A" * 127

    def test_mask_body_normal_string(self):
        ms = MaskingService([], 1024)
        assert ms.mask_body("普通文本") == "普通文本"

    def test_mask_body_custom_fields(self):
        ms = MaskingService(["my_secret"], 1024)
        result = ms.mask_body({"my_secret": "xxx", "other": "yyy"})
        assert result["my_secret"] == "***"
        assert result["other"] == "yyy"

    def test_mask_body_none(self):
        ms = MaskingService(["password"], 1024)
        assert ms.mask_body(None) is None

    def test_mask_body_int(self):
        ms = MaskingService(["password"], 1024)
        assert ms.mask_body(42) == 42


# ================================================================
# RequestDetailCollector 采集决策测试
# ================================================================


class TestCollectorDecision:
    """采集协调器决策测试"""

    def test_mode_none_never_capture(self):
        cfg = CaptureConfig(capture_mode="none")
        collector = RequestDetailCollector(cfg)
        assert collector.should_capture(True) is False
        assert collector.should_capture(False) is False

    def test_mode_full_always_capture(self):
        cfg = CaptureConfig(capture_mode="full")
        collector = RequestDetailCollector(cfg)
        assert collector.should_capture(True) is True
        assert collector.should_capture(False) is True

    def test_mode_failed_only(self):
        cfg = CaptureConfig(capture_mode="failed_only")
        collector = RequestDetailCollector(cfg)
        assert collector.should_capture(True) is False
        assert collector.should_capture(False) is True

    def test_mode_sample_rate_1(self):
        cfg = CaptureConfig(capture_mode="sample", sample_rate=1.0)
        collector = RequestDetailCollector(cfg)
        assert collector.should_capture(True) is True
        assert collector.should_capture(False) is True

    def test_mode_sample_rate_0(self):
        cfg = CaptureConfig(capture_mode="sample", sample_rate=0.0)
        collector = RequestDetailCollector(cfg)
        assert collector.should_capture(True) is False
        assert collector.should_capture(False) is False

    def test_mode_sample_rate_half(self):
        cfg = CaptureConfig(capture_mode="sample", sample_rate=0.5)
        collector = RequestDetailCollector(cfg)
        true_count = sum(1 for _ in range(1000) if collector.should_capture(True))
        assert 300 < true_count < 700


# ================================================================
# RequestDetailCollector 详情提取与容错测试
# ================================================================


def _make_case_result(success: bool = True, with_sensitive: bool = True) -> TestCaseResult:
    """构造含 2 个步骤的用例结果"""
    step1 = StepResult(
        step_name="登录",
        success=True,
        status_code=200,
        request_method="POST",
        request_url="https://api.example.com/login",
        request_headers={"Authorization": "Bearer xxx", "Content-Type": "application/json"} if with_sensitive else {},
        request_body={"username": "admin", "password": "secret"} if with_sensitive else {},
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
        request_headers={"Authorization": "Bearer xxx"} if with_sensitive else {},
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


class TestCollectorExtract:
    """采集协调器详情提取测试"""

    def test_extract_two_steps(self):
        cfg = CaptureConfig(capture_mode="full")
        collector = RequestDetailCollector(cfg)
        case_result = _make_case_result(success=True)
        details = collector.collect(case_result)
        assert details is not None
        assert len(details) == 2
        assert details[0].step_index == 0
        assert details[1].step_index == 1
        assert details[0].step_name == "登录"
        assert details[1].step_name == "查询"

    def test_extract_masks_sensitive_headers(self):
        cfg = CaptureConfig(capture_mode="full")
        collector = RequestDetailCollector(cfg)
        case_result = _make_case_result(success=True)
        details = collector.collect(case_result)
        assert details[0].request_headers["Authorization"] == "***"
        assert details[0].request_headers["Content-Type"] == "application/json"

    def test_extract_masks_sensitive_body(self):
        cfg = CaptureConfig(capture_mode="full")
        collector = RequestDetailCollector(cfg)
        case_result = _make_case_result(success=True)
        details = collector.collect(case_result)
        assert details[0].request_body["password"] == "***"
        assert details[0].request_body["username"] == "admin"

    def test_extract_preserves_assert_results(self):
        cfg = CaptureConfig(capture_mode="full")
        collector = RequestDetailCollector(cfg)
        case_result = _make_case_result(success=True)
        details = collector.collect(case_result)
        assert len(details[0].assert_results) == 1
        assert details[0].assert_results[0].passed is True

    def test_collect_returns_none_when_not_capture(self):
        cfg = CaptureConfig(capture_mode="none")
        collector = RequestDetailCollector(cfg)
        case_result = _make_case_result(success=True)
        assert collector.collect(case_result) is None

    def test_collect_failed_only_skips_success(self):
        cfg = CaptureConfig(capture_mode="failed_only")
        collector = RequestDetailCollector(cfg)
        case_result = _make_case_result(success=True)
        assert collector.collect(case_result) is None

    def test_collect_failed_only_captures_failure(self):
        cfg = CaptureConfig(capture_mode="failed_only")
        collector = RequestDetailCollector(cfg)
        case_result = _make_case_result(success=False)
        details = collector.collect(case_result)
        assert details is not None
        assert len(details) == 2

    def test_collect_exception_returns_none(self):
        cfg = CaptureConfig(capture_mode="full")
        collector = RequestDetailCollector(cfg)

        class BadResult:
            success = True
            step_results = [None]

        assert collector.collect(BadResult()) is None


# ================================================================
# RequestDetailCollector 内存降级测试
# ================================================================


class TestCollectorDegradation:
    """采集协调器内存降级测试"""

    def test_degradation_triggers(self):
        cfg = CaptureConfig(capture_mode="full")
        collector = RequestDetailCollector(cfg)
        collector.MAX_MEMORY_BYTES = 1024
        case_result = _make_case_result(success=True)
        for _ in range(50):
            collector.collect(case_result)
            if collector.degraded:
                break
        assert collector.degraded is True

    def test_degraded_acts_as_failed_only(self):
        cfg = CaptureConfig(capture_mode="full")
        collector = RequestDetailCollector(cfg)
        collector.MAX_MEMORY_BYTES = 1024
        case_result = _make_case_result(success=True)
        for _ in range(50):
            collector.collect(case_result)
        assert collector.should_capture(True) is False
        assert collector.should_capture(False) is True

    def test_no_degradation_under_normal_load(self):
        cfg = CaptureConfig(capture_mode="full")
        collector = RequestDetailCollector(cfg)
        case_result = _make_case_result(success=True)
        for _ in range(10):
            collector.collect(case_result)
        assert collector.degraded is False


# ================================================================
# LoadTestResult.to_dict() 输出 samples 测试
# ================================================================


class TestLoadTestResultToDict:
    """LoadTestResult.to_dict() 输出 samples 测试"""

    def test_to_dict_contains_samples(self):
        from smartapi.core.load_test import LoadTestConfig, LoadTestResult, Sample

        config = LoadTestConfig(case_file="test.yaml", duration=1)
        result = LoadTestResult(config)
        result.add_sample(Sample(elapsed_sec=0.012, latency=45.6, success=True, status_code=200))
        result.add_sample(Sample(elapsed_sec=0.045, latency=38.2, success=False, status_code=500, error="timeout"))

        data = result.to_dict()
        assert "samples" in data
        assert len(data["samples"]) == 2
        assert data["samples"][0]["elapsed_sec"] == 0.012
        assert data["samples"][1]["latency"] == 38.2

    def test_to_dict_sample_without_details(self):
        from smartapi.core.load_test import LoadTestConfig, LoadTestResult, Sample

        config = LoadTestConfig(case_file="test.yaml", duration=1)
        result = LoadTestResult(config)
        result.add_sample(Sample(elapsed_sec=0.01, latency=10.0, success=True, status_code=200))

        data = result.to_dict()
        assert "request_details" not in data["samples"][0]

    def test_to_dict_sample_with_details(self):
        from smartapi.core.load_test import LoadTestConfig, LoadTestResult, Sample

        config = LoadTestConfig(case_file="test.yaml", duration=1)
        result = LoadTestResult(config)
        detail = RequestDetail(step_index=0, step_name="登录", request_method="POST")
        result.add_sample(Sample(elapsed_sec=0.01, latency=10.0, success=True, status_code=200, request_details=[detail]))

        data = result.to_dict()
        assert "request_details" in data["samples"][0]
        assert data["samples"][0]["request_details"][0]["step_name"] == "登录"

    def test_to_dict_preserves_existing_fields(self):
        from smartapi.core.load_test import LoadTestConfig, LoadTestResult, Sample

        config = LoadTestConfig(case_file="test.yaml", duration=1)
        result = LoadTestResult(config)
        result.add_sample(Sample(elapsed_sec=0.01, latency=10.0, success=True, status_code=200))

        data = result.to_dict()
        assert "config" in data
        assert "started_at" in data
        assert "summary" in data or "total_requests" in data
        assert "status_codes" in data
        assert "per_second" in data

    def test_to_dict_config_contains_capture(self):
        from smartapi.core.load_test import LoadTestConfig, LoadTestResult

        config = LoadTestConfig(case_file="test.yaml", duration=1)
        result = LoadTestResult(config)
        data = result.to_dict()
        assert "capture" in data["config"]
        assert data["config"]["capture"]["capture_mode"] == "failed_only"