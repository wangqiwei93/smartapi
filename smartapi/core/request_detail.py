"""请求详情采集与脱敏模块

在接口压测过程中采集每次请求的完整详情（请求方法、URL、请求头、请求体、
响应状态码、响应头、响应体、断言结果等），经脱敏处理后附加到压测样本上，
最终随压测结果写入 result.json 与 report.html，供测试工程师下钻分析。

核心组件：
    - CaptureConfig：采集配置模型（粒度/采样率/分页/脱敏清单/体长上限）
    - RequestDetail：单步骤请求详情数据模型
    - MaskingService：敏感字段脱敏服务
    - RequestDetailCollector：采集协调器（决策/提取/脱敏/内存降级）
"""

from __future__ import annotations

import json
import random
import re
import threading
from typing import Any, Literal, Optional

from loguru import logger
from pydantic import BaseModel, Field

from smartapi.core.models import AssertResult, TestCaseResult


# ================================================================
# 采集配置
# ================================================================


class CaptureConfig(BaseModel):
    """请求详情采集配置"""

    capture_mode: Literal["full", "failed_only", "sample", "none"] = Field(
        default="failed_only", description="采集粒度"
    )
    sample_rate: float = Field(default=0.1, description="采样率，仅 sample 模式生效")
    page_size: int = Field(default=100, description="请求详情列表单页条数")
    mask_fields: list[str] = Field(
        default_factory=lambda: [
            "Authorization",
            "Cookie",
            "Set-Cookie",
            "password",
            "token",
            "secret",
            "apikey",
        ],
        description="脱敏字段名清单",
    )
    max_body_length: int = Field(default=1048576, description="单次请求体/响应体最大展示字符数")

    def validate_capture(self) -> None:
        """显式校验采集配置合法性，非法时抛出 ValueError"""
        valid_modes = ("full", "failed_only", "sample", "none")
        if self.capture_mode not in valid_modes:
            raise ValueError(f"采集粒度取值非法，合法值为 {'/'.join(valid_modes)}")
        if not (0.0 <= self.sample_rate <= 1.0):
            raise ValueError("采样率必须在 0~1 之间")
        if self.page_size < 1:
            raise ValueError("单页条数必须为正整数")
        if self.max_body_length < 1:
            raise ValueError("体长上限必须为正整数")
        if not isinstance(self.mask_fields, list) or not all(isinstance(f, str) for f in self.mask_fields):
            raise ValueError("脱敏字段清单必须为字符串列表")


# ================================================================
# 请求详情数据模型
# ================================================================


class RequestDetail(BaseModel):
    """单步骤请求详情（已脱敏）"""

    step_index: int = Field(ge=0, description="步骤序号，从 0 开始")
    step_name: str = Field(description="步骤名称")
    request_method: Optional[str] = None
    request_url: Optional[str] = None
    request_headers: dict[str, str] = Field(default_factory=dict)
    request_body: Any = None
    status_code: Optional[int] = None
    response_headers: dict[str, str] = Field(default_factory=dict)
    response_body: Any = None
    assert_results: list[AssertResult] = Field(default_factory=list)
    error: Optional[str] = None


# ================================================================
# 脱敏服务
# ================================================================


_BASE64_LONG_RE = re.compile(r"^[A-Za-z0-9+/]{128,}={0,2}$")
_ENC_RE = re.compile(r"^ENC\(.+\)$")


class MaskingService:
    """敏感字段脱敏服务

    按字段名（不区分大小写）与疑似敏感格式（ENC() 包裹、长度 ≥128 的 base64 串）
    对请求/响应头与体进行遮蔽处理。
    """

    _MASKED = "***"

    def __init__(self, mask_fields: list[str], max_body_length: int) -> None:
        self._field_set = {f.lower() for f in mask_fields}
        self._max_body_length = max_body_length

    def mask_headers(self, headers: dict[str, str]) -> dict[str, str]:
        """按字段名（不区分大小写）脱敏请求/响应头"""
        if not headers:
            return {}
        return {
            k: (self._MASKED if k.lower() in self._field_set else v)
            for k, v in headers.items()
        }

    def mask_body(self, body: Any) -> Any:
        """递归脱敏请求/响应体中的敏感字段与疑似敏感格式串"""
        return self._mask_value(body)

    def _mask_value(self, value: Any) -> Any:
        if isinstance(value, dict):
            return {
                k: (self._MASKED if k.lower() in self._field_set else self._mask_value(v))
                for k, v in value.items()
            }
        if isinstance(value, list):
            return [self._mask_value(v) for v in value]
        if isinstance(value, str):
            if _ENC_RE.match(value) or _BASE64_LONG_RE.match(value):
                return self._MASKED
        return value


# ================================================================
# 采集协调器
# ================================================================


class RequestDetailCollector:
    """请求详情采集协调器

    根据采集配置决策是否采集每次迭代的请求详情，提取并脱敏后返回；
    内存占用超限时自动降级为 failed_only 采集，避免 OOM。
    """

    MAX_MEMORY_BYTES = 256 * 1024 * 1024  # 256MB

    def __init__(self, config: CaptureConfig) -> None:
        self._config = config
        self._masker = MaskingService(config.mask_fields, config.max_body_length)
        self._estimated_bytes = 0
        self._degraded = False
        self._lock = threading.Lock()
        self._local = threading.local()

    @property
    def degraded(self) -> bool:
        """是否已触发内存降级"""
        return self._degraded

    def _rng(self) -> random.Random:
        """获取线程局部随机数实例，避免锁竞争"""
        if not hasattr(self._local, "rng"):
            self._local.rng = random.Random()
        return self._local.rng

    def should_capture(self, success: bool) -> bool:
        """按采集粒度与内存降级状态决策是否采集"""
        mode = self._config.capture_mode
        if self._degraded:
            mode = "failed_only"
        if mode == "none":
            return False
        if mode == "full":
            return True
        if mode == "failed_only":
            return not success
        if mode == "sample":
            return self._rng().random() < self._config.sample_rate
        return False

    def collect(self, case_result: TestCaseResult) -> Optional[list[RequestDetail]]:
        """提取并脱敏请求详情；不采集或异常时返回 None"""
        if not self.should_capture(case_result.success):
            return None
        try:
            details = self._extract(case_result)
            self._account_memory(details)
            return details
        except Exception as e:  # noqa: BLE001
            logger.warning(f"请求详情采集跳过: {e}")
            return None

    def _extract(self, case_result: TestCaseResult) -> list[RequestDetail]:
        """从用例结果中提取每个步骤的请求详情并脱敏"""
        result = []
        for idx, step in enumerate(case_result.step_results):
            result.append(
                RequestDetail(
                    step_index=idx,
                    step_name=step.step_name,
                    request_method=step.request_method,
                    request_url=step.request_url,
                    request_headers=self._masker.mask_headers(step.request_headers),
                    request_body=self._masker.mask_body(step.request_body),
                    status_code=step.status_code,
                    response_headers=self._masker.mask_headers(step.response_headers),
                    response_body=self._masker.mask_body(step.response_body),
                    assert_results=step.assert_results,
                    error=step.error,
                )
            )
        return result

    def _account_memory(self, details: list[RequestDetail]) -> None:
        """累计详情内存占用，超限时降级为 failed_only"""
        with self._lock:
            for d in details:
                try:
                    self._estimated_bytes += len(
                        json.dumps(d.model_dump(), ensure_ascii=False, default=str)
                    )
                except Exception:  # noqa: BLE001
                    pass
            if self._estimated_bytes > self.MAX_MEMORY_BYTES and not self._degraded:
                self._degraded = True
                logger.warning(
                    f"请求详情内存占用超限({self._estimated_bytes}B)，自动降级为 failed_only 采集"
                )