"""敏感信息脱敏工具（操作日志 / 执行历史 / 报告通用）

复用 core.request_detail.MaskingService 的脱敏规则，并提供：
    - mask_value: 对任意 Python 对象（dict/list/str）递归脱敏
    - mask_text:  对 JSON 文本脱敏（解析失败时用正则兜底）
"""

from __future__ import annotations

import json
import re
from typing import Any

from smartapi.core.request_detail import MaskingService

# 默认脱敏字段名（匹配时不区分大小写，包含于 Header 与 body key）
_DEFAULT_MASK_FIELDS = [
    "Authorization",
    "Cookie",
    "Set-Cookie",
    "password",
    "passwd",
    "pwd",
    "token",
    "access_token",
    "refresh_token",
    "secret",
    "client_secret",
    "app_secret",
    "api_key",
    "apikey",
    "session_id",
    "private_key",
    "credential",
]

_masker = MaskingService(_DEFAULT_MASK_FIELDS, 10**6)

# 正则兜底：匹配 "key": "value" / 'key': 'value' 文本中的敏感值
_escaped = "|".join(re.escape(f) for f in _DEFAULT_MASK_FIELDS)
_KEY_VALUE_RE = re.compile(
    r"""(?ix)(["'](?:""" + _escaped + r""")["']\s*:\s*)(["'])[^"']*([\'"])"""
)


def mask_value(value: Any) -> Any:
    """递归脱敏对象中的敏感字段，返回脱敏后的新对象"""
    return _masker.mask_body(value)


def mask_headers(headers: dict[str, str]) -> dict[str, str]:
    """脱敏请求/响应头（按字段名，不区分大小写）"""
    return _masker.mask_headers(headers)


def mask_text(text: str) -> str:
    """对 JSON 文本脱敏；非 JSON 文本用正则替换敏感字段值"""
    if not text:
        return text
    try:
        obj = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return _KEY_VALUE_RE.sub(r"\g<1>\g<2>***\g<3>", text)
    try:
        return json.dumps(mask_value(obj), ensure_ascii=False, default=str)
    except Exception:  # noqa: BLE001
        return _KEY_VALUE_RE.sub(r"\g<1>\g<2>***\g<3>", text)


def mask_request_detail(step: dict[str, Any]) -> dict[str, Any]:
    """脱敏单步骤请求详情（在结果落库/展示前调用，返回新 dict）"""
    if not isinstance(step, dict):
        return step
    masked = dict(step)
    if isinstance(masked.get("request_headers"), dict):
        masked["request_headers"] = mask_headers(masked["request_headers"])
    if isinstance(masked.get("response_headers"), dict):
        masked["response_headers"] = mask_headers(masked["response_headers"])
    if masked.get("request_body") is not None:
        masked["request_body"] = mask_value(masked["request_body"])
    if masked.get("response_body") is not None:
        masked["response_body"] = mask_value(masked["response_body"])
    return masked
