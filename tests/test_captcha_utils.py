"""验证码工具单元测试"""

import base64
import json

from common.captcha_utils import decode_base64_image


PNG_BASE64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/p9sAAAAASUVORK5CYII="
PNG_BYTES = base64.b64decode(PNG_BASE64)


def test_decode_data_url_image():
    result = decode_base64_image(f"data:image/png;base64,{PNG_BASE64}")
    assert result == PNG_BYTES


def test_decode_json_wrapped_image():
    payload = json.dumps({"data": {"img": PNG_BASE64}})
    result = decode_base64_image(payload)
    assert result == PNG_BYTES


def test_decode_base64_encoded_json_response():
    payload = json.dumps({"data": {"captchaImage": PNG_BASE64}})
    response_base64 = base64.b64encode(payload.encode()).decode()
    result = decode_base64_image(response_base64)
    assert result == PNG_BYTES
