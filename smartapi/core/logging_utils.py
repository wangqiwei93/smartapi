"""Logging helpers for keeping test output readable."""

from __future__ import annotations

from typing import Any


_HIDDEN_NAME_PARTS = ("captcha_base64", "base64", "image", "img", "file")
_MASKED_NAME_PARTS = ("password", "passwd", "pwd", "token", "authorization", "secret", "key")


def format_log_value(value: Any, name: str = "", max_length: int = 200) -> str:
    """Format a value for logs without dumping huge or sensitive payloads."""
    name_lower = name.lower()

    if any(part in name_lower for part in _MASKED_NAME_PARTS):
        return "<masked>"

    if isinstance(value, str):
        text = value
    else:
        text = repr(value)

    if any(part in name_lower for part in _HIDDEN_NAME_PARTS):
        return f"<hidden {len(text)} chars>"

    if len(text) > max_length:
        return f"{text[:max_length]}... <truncated {len(text)} chars>"

    return text
