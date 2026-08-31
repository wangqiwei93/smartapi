"""Captcha helpers shared by SmartAPI YAML scripts.

公共方法一览
============
OCR 识别（核心，前台/后台通用）
  recognize_captcha(image_bytes)           → 识别原始图片，返回候选列表
  recognize_captcha_from_base64(b64_str)   → 识别 Base64 图片，返回候选列表
  decode_base64_image(b64_str)             → Base64 → bytes 解码

获取验证码（接口地址可配置）
  fetch_captcha_image(variables, base_url, captcha_api_path, **kw)
    → 向指定接口请求验证码图片并写入 variables，返回 (img_base64, uuid)

便捷流程（获取 + OCR 一体化，保持向后兼容）
  captcha_retry_setup(variables, base_url, captcha_api_path, ...)
    → 完整流程：重新获取验证码 → OCR → 写入候选变量
"""

from __future__ import annotations

import base64
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import re
from typing import Any, Optional, Tuple

try:
    from PIL import Image, ImageEnhance, ImageFilter, ImageOps, ImageStat

    _PIL_AVAILABLE = True
except ImportError:
    _PIL_AVAILABLE = False

DEFAULT_MATH_CAPTCHA_CANDIDATES = [
    "1",
    "2",
    "3",
    "4",
    "5",
    "6",
    "7",
    "8",
    "9",
    "10",
    "11",
    "12",
]

_OCR = None


def _quiet_call(func, *args, **kwargs):
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        return func(*args, **kwargs)


def _get_ocr():
    """Create ddddocr lazily and hide its startup banner when supported."""
    global _OCR
    if _OCR is not None:
        return _OCR

    # 抑制 ddddocr 导入时打印的广告信息
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        import ddddocr

    try:
        _OCR = _quiet_call(ddddocr.DdddOcr, show_ad=False)
    except TypeError:
        _OCR = _quiet_call(ddddocr.DdddOcr)
    return _OCR


def decode_base64_image(img_base64: str) -> bytes:
    """Decode a base64 image string, with or without data-url prefix."""
    if not img_base64:
        raise ValueError("未获取到验证码图片")

    raw = img_base64.strip()
    if raw.lstrip().startswith("{"):
        try:
            payload = json.loads(raw)
            image_value = payload.get("data", payload) if isinstance(payload, dict) else None
            if isinstance(image_value, dict):
                image_value = image_value.get("img") or image_value.get("captchaImage")
            if isinstance(image_value, str):
                raw = image_value.strip()
        except json.JSONDecodeError:
            pass
    for _ in range(2):
        try:
            decoded_text = base64.b64decode(raw, validate=True).decode("utf-8")
        except (ValueError, UnicodeDecodeError, base64.binascii.Error):
            break
        if not decoded_text.lstrip().startswith("{"):
            break
        try:
            payload = json.loads(decoded_text)
        except json.JSONDecodeError:
            break
        image_value = payload.get("data", payload) if isinstance(payload, dict) else None
        if isinstance(image_value, dict):
            image_value = image_value.get("img") or image_value.get("captchaImage")
        if not isinstance(image_value, str):
            break
        raw = image_value.strip()

    if "," in raw:
        raw = raw.split(",", 1)[1]
    return base64.b64decode(raw)


# ── 图像预处理 ────────────────────────────────────────────


def _to_rgb_png(img) -> bytes:
    """把 Pillow Image 转成 RGB PNG bytes（ddddocr 所需格式）。"""
    if img.mode != "RGB":
        img = img.convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _preprocess_upscale(image_bytes: bytes, scale: int = 3) -> bytes:
    """放大图片 → 灰度化 → 增强对比度 → 去噪 → 二值化。

    放大后 ddddocr 有更多像素可识别，对短文本效果提升明显。
    """
    if not _PIL_AVAILABLE:
        return image_bytes
    try:
        img = Image.open(io.BytesIO(image_bytes))
        w, h = img.size
        img = img.resize((w * scale, h * scale), Image.LANCZOS)
        img = img.convert("L")

        # 对比度增强
        enhancer = ImageEnhance.Contrast(img)
        img = enhancer.enhance(3.0)

        # 中值滤波去噪
        img = img.filter(ImageFilter.MedianFilter(3))
        img = img.filter(ImageFilter.MedianFilter(3))

        # 动态阈值二值化
        stat = ImageStat.Stat(img)
        threshold = max(80, stat.mean[0] * 0.65)
        img = img.point(lambda x: 0 if x < threshold else 255, "1")

        return _to_rgb_png(img)
    except Exception:
        return image_bytes


def _preprocess_binary(image_bytes: bytes) -> bytes:
    """灰度化 → 增强对比度 → 二值化 → 去噪 → 返回 PNG bytes"""
    if not _PIL_AVAILABLE:
        return image_bytes
    try:
        img = Image.open(io.BytesIO(image_bytes))
        img = img.convert("L")

        enhancer = ImageEnhance.Contrast(img)
        img = enhancer.enhance(2.5)

        stat = ImageStat.Stat(img)
        threshold = stat.mean[0] * 0.7
        img = img.point(lambda x: 0 if x < threshold else 255, "1")

        img = img.filter(ImageFilter.MedianFilter(3))

        return _to_rgb_png(img)
    except Exception:
        return image_bytes


def _preprocess_equalize(image_bytes: bytes) -> bytes:
    """直方图均衡化 → 锐化 → 二值化 → 返回 PNG bytes"""
    if not _PIL_AVAILABLE:
        return image_bytes
    try:
        img = Image.open(io.BytesIO(image_bytes))
        img = img.convert("L")

        img = ImageOps.equalize(img)
        img = img.filter(ImageFilter.SHARPEN)

        img = img.point(lambda x: 0 if x < 150 else 255, "1")
        return _to_rgb_png(img)
    except Exception:
        return image_bytes


def _preprocess_invert(image_bytes: bytes) -> bytes:
    """灰度化 → 反转（白底黑字→黑底白字）→ 二值化"""
    if not _PIL_AVAILABLE:
        return image_bytes
    try:
        img = Image.open(io.BytesIO(image_bytes))
        img = img.convert("L")

        enhancer = ImageEnhance.Contrast(img)
        img = enhancer.enhance(2.0)
        img = ImageOps.invert(img)

        img = img.filter(ImageFilter.MedianFilter(3))
        img = img.point(lambda x: 0 if x < 128 else 255, "1")
        return _to_rgb_png(img)
    except Exception:
        return image_bytes


def _preprocess_minimal(image_bytes: bytes) -> bytes:
    """仅灰度化 + 轻微增强，保留原始字符边缘信息。"""
    if not _PIL_AVAILABLE:
        return image_bytes
    try:
        img = Image.open(io.BytesIO(image_bytes))
        img = img.convert("L")
        enhancer = ImageEnhance.Contrast(img)
        img = enhancer.enhance(1.5)
        return _to_rgb_png(img)
    except Exception:
        return image_bytes


def _preprocess_morphology(image_bytes: bytes) -> bytes:
    """形态学去噪：先腐蚀去掉噪点，再膨胀恢复字符笔画 → 二值化。

    适合有大量椒盐噪点的验证码，能有效清理背景干扰。
    """
    if not _PIL_AVAILABLE:
        return image_bytes
    try:
        img = Image.open(io.BytesIO(image_bytes))
        img = img.convert("L")

        # 对比度增强
        enhancer = ImageEnhance.Contrast(img)
        img = enhancer.enhance(2.5)

        # 二值化（偏保守的阈值，保留字符边缘）
        stat = ImageStat.Stat(img)
        threshold = min(140, max(90, stat.mean[0] * 0.55))
        img = img.point(lambda x: 0 if x < threshold else 255, "1")

        # 形态学：先腐蚀去小噪点 → 膨胀恢复字符
        img = img.filter(ImageFilter.MinFilter(3))  # 腐蚀
        img = img.filter(ImageFilter.MaxFilter(3))  # 膨胀

        # 再轻微平滑
        img = img.filter(ImageFilter.MedianFilter(3))

        return _to_rgb_png(img)
    except Exception:
        return image_bytes


def _preprocess_sharpen(image_bytes: bytes) -> bytes:
    """锐化 + 自适应二值化，适合边缘模糊的验证码。"""
    if not _PIL_AVAILABLE:
        return image_bytes
    try:
        img = Image.open(io.BytesIO(image_bytes))
        img = img.convert("L")

        # 直方图均衡
        img = ImageOps.equalize(img)

        # 强锐化
        img = img.filter(ImageFilter.SHARPEN)
        img = img.filter(ImageFilter.SHARPEN)

        # 自适应阈值
        stat = ImageStat.Stat(img)
        threshold = max(110, stat.mean[0] * 0.6)
        img = img.point(lambda x: 0 if x < threshold else 255, "1")

        img = img.filter(ImageFilter.MedianFilter(3))

        return _to_rgb_png(img)
    except Exception:
        return image_bytes


# ── OCR 文本处理 ──────────────────────────────────────────

# 单字符混淆映射表（用于 str.translate 批量替换，比循环 replace 快 3-5 倍）
_CHAR_REPLACE_TABLE = str.maketrans({
    "x": "*", "X": "*", "t": "+", "l": "1", "i": "1", "I": "1",
    "z": "2", "Z": "2", "S": "5", "s": "5", "o": "0", "O": "0",
    "y": "+", "Y": "+", "T": "+", "L": "1", "B": "8", "b": "6",
    "g": "9", "q": "9", "a": "4", "A": "4", "r": "+",
    "?": None, ",": None, ".": None,  # None → 删除该字符
})

# 多字符替换（中文数字等）
_MULTI_CHAR_REPLACEMENTS = [
    ("一", "1"), ("二", "2"), ("三", "3"), ("四", "4"), ("五", "5"),
    ("六", "6"), ("七", "7"), ("八", "8"), ("九", "9"),
]

# 允许保留的字符集（预编译 frozenset，避免每次构造）
_VALID_CAPTCHA_CHARS = frozenset("0123456789+-*/ =")


def _enhance_ocr_result(raw_code: str) -> str:
    """增强 OCR 识别结果：清理常见混淆字符并尝试修正数学表达式结构。"""
    code = raw_code.strip()

    # 第一阶段：批量单字符替换（translate 比逐次 replace 快 3-5 倍）
    code = code.translate(_CHAR_REPLACE_TABLE)

    # 第二阶段：多字符替换（中文数字）
    for old, new in _MULTI_CHAR_REPLACEMENTS:
        code = code.replace(old, new)

    # 第三阶段：过滤非数学字符
    cleaned = "".join(c for c in code if c in _VALID_CAPTCHA_CHARS)
    return cleaned.strip()


def _parse_math_expression(code: str) -> list[str]:
    """从增强后的 OCR 结果中解析数学表达式，返回候选计算结果列表。

    返回顺序：精确匹配优先 → 无运算符时按算术合理性排序。
    """
    # — 精确模式：数字 运算符 数字 [= ?] —
    match = re.search(r"(\d+)\s*([+\-*/])\s*(\d+)", code)
    if match:
        a = int(match.group(1))
        op = match.group(2)
        b = int(match.group(3))
        if op == "+":
            return [str(a + b)]
        elif op == "-":
            return [str(a - b)] if a >= b else [str(b - a)]
        elif op == "*" or op == "/":
            if op == "*":
                return [str(a * b)]
            if op == "/" and b != 0:
                return [str(a // b)]

        # 运算符模糊：按可能性排序
        results = set()
        if a + b >= 0:
            results.add(a + b)
        if a - b >= 0:
            results.add(a - b)
        if b - a >= 0:
            results.add(b - a)
        if a * b > 0:
            results.add(a * b)
        return [str(r) for r in sorted(results)]

    # — 没有运算符：OCR 丢失了 + - * 符号 —
    # 典型场景：ddddocr 把 "9-7=?" 读成 "977"
    numbers = re.findall(r"\d+", code)
    if not numbers:
        return []

    # 提取所有单独数字
    all_digits: list[int] = []
    for num_str in numbers:
        for char in num_str:
            if char.isdigit() and len(all_digits) < 4:
                all_digits.append(int(char))

    if len(all_digits) < 2:
        return [numbers[0]]

    # 去重但保持遇到顺序（第一个出现的数字最重要）
    seen = set()
    unique_digits: list[int] = []
    for d in all_digits:
        if d not in seen:
            seen.add(d)
            unique_digits.append(d)

    # 优先级排序：加法 > 减法 > 乘法，且优先不同数字的组合
    results_ordered: list[str] = []
    used_pairs = set()

    def _add_result(val: int, prio: int) -> None:
        key = str(val)
        if key not in used_pairs:
            used_pairs.add(key)
            results_ordered.append(key)

    # 优先：前两个不同数字的加法
    if len(unique_digits) >= 2:
        a, b = unique_digits[0], unique_digits[1]
        _add_result(a + b, 0)
        if a - b >= 0:
            _add_result(a - b, 1)
        if b - a >= 0:
            _add_result(b - a, 1)
        if a * b > 0:
            _add_result(a * b, 2)

    # 其余数字对的组合（加、减、乘）
    for i in range(len(all_digits)):
        for j in range(i + 1, len(all_digits)):
            a, b = all_digits[i], all_digits[j]
            if a + b >= 0:
                _add_result(a + b, 3)
            if a - b >= 0:
                _add_result(a - b, 3)
            if b - a >= 0:
                _add_result(b - a, 3)
            if a * b > 0:
                _add_result(a * b, 3)

    return results_ordered if results_ordered else [str(all_digits[0])]


def _ocr_raw(image_bytes: bytes) -> str:
    """执行一次 OCR 并返回原始文本字符串。"""
    ocr = _get_ocr()
    result = _quiet_call(ocr.classification, image_bytes)
    return result.decode() if isinstance(result, bytes) else str(result)


def _process_ocr_text(raw_code: str) -> tuple[list[str], bool]:
    """对 OCR 原始文本做增强+解析，返回 (候选列表, 是否为精确匹配)。"""
    enhanced = _enhance_ocr_result(raw_code)
    candidates = _parse_math_expression(enhanced)
    # 精确匹配：只有1个候选，且原始文本中有明显的运算符
    is_exact = len(candidates) == 1 and bool(re.search(r"[+\-*/]", raw_code))
    return candidates, is_exact


# ── 多策略 OCR 主函数 ─────────────────────────────────────


def recognize_captcha(image_bytes: bytes, early_return: bool = True) -> list[str]:
    """【公共OCR方法】识别数学验证码图片，返回候选结果列表。

    这是验证码OCR的公共入口，与验证码图片来源（前台接口/后台接口）无关，
    前台和后台都可以复用。

    Args:
        image_bytes: 验证码图片二进制数据（PNG/JPEG等格式均可）
        early_return: 原始图精确匹配后是否立即返回（默认 True，最常见场景）

    Returns:
        候选识别结果列表（字符串），按优先级从高到低排列。
        返回空列表表示识别失败，调用方可使用 DEFAULT_MATH_CAPTCHA_CANDIDATES 兜底。

    使用示例::

        # 在 YAML setup_script 中
        from common.captcha_utils import recognize_captcha, decode_base64_image

        img_bytes = decode_base64_image(variables.get("captcha_base64"))
        candidates = recognize_captcha(img_bytes)
        variables.set_step_vars({
            "captcha_result": candidates[0] if candidates else "0",
        })
    """
    return ocr_math_captcha(image_bytes, early_return=early_return)


def recognize_captcha_from_base64(img_base64: str, early_return: bool = True) -> list[str]:
    """【公共OCR方法】从Base64编码字符串识别数学验证码，返回候选结果列表。

    封装了 Base64 解码 + OCR 识别两步操作，适合直接在 YAML setup_script 中调用。

    Args:
        img_base64: Base64 编码的验证码图片（可带 data:image/...;base64, 前缀）
        early_return: 原始图精确匹配后是否立即返回（默认 True）

    Returns:
        候选识别结果列表，按优先级从高到低排列

    使用示例::

        from common.captcha_utils import recognize_captcha_from_base64
        candidates = recognize_captcha_from_base64(variables.get("captcha_base64"))
        variables.set_step_vars({"captcha_result": candidates[0] if candidates else "0"})
    """
    image_bytes = decode_base64_image(img_base64)
    return recognize_captcha(image_bytes, early_return=early_return)


def ocr_math_captcha(image_bytes: bytes, early_return: bool = True) -> list[str]:
    """识别数学验证码 - 8种策略组合，投票制排序，返回候选列表。

    优化点：
    - 原始图精确匹配直接返回（early_return=True），跳过后续处理，最常见场景提速 5-10 倍
    - 去除冗余策略：均衡化→已合入锐化；2x放大+反转→由独立策略覆盖
    - 策略按处理速度重排，轻量优先
    - 策略列表化，消除重复代码

    推荐使用公共方法 recognize_captcha() 替代此函数。

    Args:
        image_bytes: 验证码图片二进制数据
        early_return: 原始图精确匹配后是否立即返回（默认 True）
    """
    try:
        exact_candidates: list[str] = []
        fallback_candidates: list[str] = []

        def _vote(raw_text: str) -> None:
            """对一次 OCR 结果投票：精确匹配→exact，否则→fallback。"""
            nonlocal exact_candidates, fallback_candidates
            cands, exact = _process_ocr_text(raw_text)
            (exact_candidates if exact else fallback_candidates).extend(cands)

        # ── 策略0：原始图片（最快路径）──
        _vote(_ocr_raw(image_bytes))

        # 快速通道：原始图精确匹配 → 直接返回（最常见情况）
        if early_return and exact_candidates:
            # 去重保持顺序
            return list(dict.fromkeys(exact_candidates))

        # ── 预处理策略（按处理速度从快到慢排列）──
        # 每个策略定义：(名称, 预处理函数)
        # 注意：_preprocess_equalize 已移除 — 其功能被 _preprocess_sharpen 完全覆盖
        _STRATEGIES = [
            ("binary",     _preprocess_binary),                       # ~二值化，最快
            ("minimal",    _preprocess_minimal),                      # ~轻微增强
            ("invert",     _preprocess_invert),                        # ~反转
            ("sharpen",    _preprocess_sharpen),                       # ~锐化（含均衡化）
            ("morphology", _preprocess_morphology),                    # ~形态学去噪
            ("upscale_3x", lambda b: _preprocess_upscale(b, 3)),      # ~3倍放大
            ("upscale_4x", lambda b: _preprocess_upscale(b, 4)),      # ~4倍放大（极小图）
        ]

        for _name, pre_fn in _STRATEGIES:
            try:
                processed = pre_fn(image_bytes)
            except Exception:
                continue
            if processed == image_bytes:
                continue  # 预处理无变化，跳过
            _vote(_ocr_raw(processed))

        # ── 投票排序 ──
        # 精确匹配优先 → 按出现频率降序
        exact_ordered = list(dict.fromkeys(exact_candidates))
        exact_seen = frozenset(exact_ordered)

        freq = Counter(fallback_candidates)
        fallback_ordered = [item for item, _ in freq.most_common()
                            if item not in exact_seen]

        merged = exact_ordered + fallback_ordered
        return merged if merged else DEFAULT_MATH_CAPTCHA_CANDIDATES.copy()

    except ImportError:
        return DEFAULT_MATH_CAPTCHA_CANDIDATES.copy()
    except Exception:
        return DEFAULT_MATH_CAPTCHA_CANDIDATES.copy()


# ── 公共：获取验证码图片 ───────────────────────────────────


def _get_field(data: dict, field_path: str):
    """从嵌套字典中按点号路径取值，如 'data.img' → data['data']['img']。"""
    for key in field_path.split("."):
        if isinstance(data, dict):
            data = data.get(key)
        else:
            return None
    return data


def fetch_captcha_image(
    variables: Any,
    base_url: str,
    *,
    captcha_api_path: str = "/api/getCaptchaImage",
    timeout: int = 10,
    image_var: str = "captcha_base64",
    uuid_var: str = "captcha_uuid",
    img_field: str = "data.img",
    uuid_field: str = "data.uuid",
    client: Any = None,
) -> Tuple[Optional[str], Optional[str]]:
    """【公共方法】向指定接口请求验证码图片，写入 variables 并返回 (img_base64, uuid)。

    前台和后台可传入不同的 captcha_api_path 来调用各自的验证码接口，
    OCR 识别部分复用公共的 recognize_captcha_from_base64 / recognize_captcha。

    Args:
        variables: SmartAPI 变量管理器
        base_url: 服务根地址
        captcha_api_path: 获取验证码图片的接口路径
        timeout: HTTP 请求超时时间（秒）
        image_var: 验证码图片写入 variables 的变量名
        uuid_var: 验证码UUID写入 variables 的变量名
        img_field: 响应中图片字段路径（点号分隔）
        uuid_field: 响应中UUID字段路径（点号分隔）
        client: 可选的 httpx.Client 实例，用于复用 HTTP 会话（cookie 等）。
                传入后请求会使用该 client，确保与主测试流程在同一 session。

    Returns:
        (img_base64: str | None, uuid: str | None)
    """
    import httpx

    url = f"{base_url.rstrip('/')}/{captcha_api_path.lstrip('/')}"
    try:
        if client is not None and hasattr(client, "get"):
            resp = client.get(
                url,
                headers={"User-Agent": "SmartAPI-Test/0.1"},
                timeout=timeout,
            )
        else:
            resp = httpx.get(
                url,
                headers={"User-Agent": "SmartAPI-Test/0.1"},
                timeout=timeout,
                verify=False,
            )
        resp.raise_for_status()
        data = resp.json()
    except Exception:
        return None, None

    img_val = _get_field(data, img_field)
    uuid_val = _get_field(data, uuid_field)
    if not img_val:
        return None, uuid_val

    # 写入 variables
    updates = {image_var: img_val}
    if uuid_val is not None:
        updates[uuid_var] = uuid_val
    variables.set_step_vars(updates)

    return img_val, uuid_val


# ── 便捷方法：从步骤1 extract 的图片做 OCR（不重新获取验证码）──


def ocr_captcha_from_step(
    variables: Any,
    *,
    image_var: str = "captcha_base64",
    result_var: str = "captcha_result",
    candidates_var: str = "captcha_all_candidate",
    uuid_var: str = "captcha_uuid",
    candidates_per_image: int = 0,
    fallback_result: str = "0",
    base_url: str = "",
    captcha_api_path: str = "/api/getCaptchaImage",
    max_fetch: int = 5,
    client: Any = None,
) -> None:
    """从 variables 中读取步骤1 extract 出的验证码图片 → OCR → 写入结果变量。

    【优化】当候选结果耗尽时会自动重新获取新的验证码图片（需要提供 base_url 和 client），
    避免反复对同一张图片做 OCR 的死循环。

    与 ``captcha_retry_setup`` 的区别：
    - 本方法优先使用上游步骤 extract 的图片，候选耗尽后才重新获取
    - 适合「步骤1 GET 验证码 + extract 图片/UUID，步骤2 POST 登录」的标准两段式流程
    - 内置候选遍历：同一张图片的多个 OCR 候选依次尝试后才重新获取

    在 YAML setup_script 中一行调用::

        from common.captcha_utils import ocr_captcha_from_step
        ocr_captcha_from_step(variables, candidates_per_image=3, base_url="https://xxx.com", client=client)

    Args:
        variables: SmartAPI 变量管理器（setup_script 自动注入）
        image_var: 验证码图片变量名（默认 captcha_base64）
        result_var: 识别结果写入的变量名（默认 captcha_result）
        candidates_var: 候选列表变量名（JSON字符串，默认 captcha_all_candidate）
        uuid_var: 验证码UUID变量名（用于日志）
        candidates_per_image: 每张图片尝试的候选数上限（0=全部尝试）
        fallback_result: OCR失败时的兜底值
        base_url: 服务根地址，用于候选耗尽后重新获取验证码（留空则不重新获取）
        captcha_api_path: 获取验证码的接口路径
        max_fetch: 最多重新获取验证码的次数（防无限循环）
        client: httpx.Client 实例，复用 executor 的 HTTP 会话（保持 cookie 一致性）
    """
    import time as _time

    retry_idx_key = "captcha_retry_index"
    fetch_count_key = "captcha_fetch_count"

    # ── 候选遍历：上一次 OCR 还有剩余候选，直接用下一个 ──
    all_candidates_json = variables.get(candidates_var, "[]")
    retry_index = int(variables.get(retry_idx_key, 0))

    try:
        all_candidates: list[str] = (
            json.loads(all_candidates_json) if all_candidates_json else []
        )
    except (json.JSONDecodeError, TypeError):
        all_candidates = []

    max_cand = candidates_per_image if candidates_per_image > 0 else len(all_candidates)

    if all_candidates and retry_index < len(all_candidates) and retry_index < max_cand:
        next_result = all_candidates[retry_index]
        uuid_tail = str(variables.get(uuid_var, ""))[-6:]
        print(
            f"[captcha] 🔄 候选遍历 [{retry_index + 1}/{min(len(all_candidates), max_cand)}]: "
            f"code={next_result}, uuid=...{uuid_tail}",
            flush=True,
        )
        variables.set_step_vars({
            result_var: next_result,
            retry_idx_key: retry_index + 1,
        })
        return

    # ── 候选耗尽 → 如果需要，自动重新获取验证码 ──
    fetch_count = int(variables.get(fetch_count_key, 0))
    if base_url and fetch_count < max_fetch:
        print(
            f"[captcha] 🔄 候选耗尽，自动重新获取验证码 "
            f"[{fetch_count + 1}/{max_fetch}] ...",
            flush=True,
        )
        try:
            img_val, new_uuid = fetch_captcha_image(
                variables,
                base_url,
                captcha_api_path=captcha_api_path,
                image_var=image_var,
                uuid_var=uuid_var,
                client=client,
            )
        except Exception as e:
            print(f"[captcha] ❌ 重新获取验证码失败: {e}", flush=True)
            img_val = None

        if img_val:
            # 保存调试图片
            _save_debug_image(
                img_val,
                f"captcha_refetch_{fetch_count}_{_time.strftime('%H%M%S')}.png",
            )
            variables.set_step_vars({fetch_count_key: fetch_count + 1})
            # 不 return，继续下面对新图片做 OCR
        else:
            print("[captcha] ⚠️ 重新获取的验证码为空，使用兜底值", flush=True)
            variables.set_step_vars({
                result_var: fallback_result,
                candidates_var: json.dumps([]),
                retry_idx_key: 0,
                fetch_count_key: fetch_count + 1,
            })
            return

    # ── 候选耗尽或首次调用 → OCR 当前图片 ──
    img_b64 = variables.get(image_var)
    if not img_b64:
        print("[captcha] ⚠️ 未获取到验证码图片", flush=True)
        variables.set_step_vars({
            result_var: fallback_result,
            candidates_var: json.dumps([]),
            retry_idx_key: 0,
        })
        return

    # Base64 解码
    image_content = decode_base64_image(img_b64)

    # ddddocr 多策略识别 → 数字枚举 → 全组合计算
    candidates = _ocr_simple_enumerate(image_content, debug_prefix=f"[fetch{fetch_count}]")

    # 写入变量
    captcha_result = candidates[0] if candidates else fallback_result
    variables.set_step_vars({
        result_var: captcha_result,
        candidates_var: json.dumps(candidates, ensure_ascii=False),
        retry_idx_key: 1 if len(candidates) > 1 else len(candidates),
    })


def _ocr_simple_enumerate(image_bytes: bytes, debug_prefix: str = "") -> list[str]:
    """单次 ddddocr 识别 → 提取所有数字 → 枚举全部可能的加减乘结果。

    【优化】增加了图像预处理和多策略识别，提升数学算式识别率。

    Returns:
        候选结果列表（字符串），优先返回最可能的正确答案。
        失败时返回兜底 1-12。
    """
    from collections import Counter

    # ── 多策略图像预处理 + 投票 ──
    strategies = [
        ("原始", lambda b: b),
        ("二值化", _preprocess_binary),
        ("轻微增强", _preprocess_minimal),
        ("放大3x", lambda b: _preprocess_upscale(b, 3)),
        ("锐化", _preprocess_sharpen),
    ]

    all_raw_texts: list[str] = []
    for name, pre_fn in strategies:
        try:
            processed = pre_fn(image_bytes)
            raw = _ocr_raw(processed)
            all_raw_texts.append(raw)
            if debug_prefix:
                print(f"[captcha] 📷 [{name}] OCR: '{raw}'", flush=True)
        except Exception:
            continue

    if not all_raw_texts:
        return DEFAULT_MATH_CAPTCHA_CANDIDATES.copy()

    # 优先使用出现频率最高的原始识别结果
    text_counter = Counter(all_raw_texts)
    most_common_text = text_counter.most_common(1)[0][0]
    print(f"[captcha] 📷 最终选用 OCR: '{most_common_text}' (投票: {text_counter})", flush=True)

    # ── 文本增强 ──
    code = _enhance_ocr_result(most_common_text)
    print(f"[captcha] 🔧 增强后: '{code}'", flush=True)

    # ── 优先精确匹配数学表达式 "数字 op 数字" (支持 + - *) ──
    exact_match = re.search(r"(\d)\s*([+\-*])\s*(\d)", code)
    if exact_match:
        a, op, b = int(exact_match.group(1)), exact_match.group(2), int(exact_match.group(3))
        if op == "-":
            result = a - b
            print(f"[captcha] ✅ 精确匹配: {a}-{b}={result}", flush=True)
            return [str(result)]
        elif op == "+":
            result = a + b
            print(f"[captcha] ✅ 精确匹配: {a}+{b}={result}", flush=True)
            return [str(result)]
        elif op == "*":
            result = a * b
            print(f"[captcha] ✅ 精确匹配: {a}*{b}={result}", flush=True)
            return [str(result)]

    # ── 提取所有数字，枚举组合 ──
    numbers = re.findall(r"\d+", code)
    if not numbers:
        return DEFAULT_MATH_CAPTCHA_CANDIDATES.copy()

    # 打散为单数字（最多4个）
    all_nums: list[int] = []
    for num_str in numbers:
        for ch in num_str:
            if len(all_nums) < 4:
                all_nums.append(int(ch))

    valid_results: set[int] = set()

    if len(all_nums) >= 2:
        # 优先：前两个数字的减法（最常见验证码类型如 9-7=?）
        a, b = all_nums[0], all_nums[1]
        if a - b >= 0:
            valid_results.add(a - b)
        if b - a >= 0:
            valid_results.add(b - a)
        # 然后是加法
        valid_results.add(a + b)
        # 乘法（较少见）
        if a * b > 0:
            valid_results.add(a * b)

        # 其余数字对的组合
        for i in range(len(all_nums)):
            for j in range(i + 1, len(all_nums)):
                a, b = all_nums[i], all_nums[j]
                if a - b >= 0:
                    valid_results.add(a - b)
                if b - a >= 0:
                    valid_results.add(b - a)
                valid_results.add(a + b)
                if a * b > 0:
                    valid_results.add(a * b)
    elif numbers:
        valid_results.add(int(numbers[0]))

    if not valid_results:
        return DEFAULT_MATH_CAPTCHA_CANDIDATES.copy()

    # 排序：小结果优先（验证码通常是 0-20 之间）
    sorted_results = sorted(valid_results)
    result_strs = [str(r) for r in sorted_results]
    print(f"[captcha] ✅ 候选结果 ({len(result_strs)}个): {result_strs}", flush=True)
    return result_strs


def set_math_captcha_vars(
    variables: Any,
    image_var: str = "captcha_base64",
    result_var: str = "captcha_result",
    candidates_var: str = "captcha_all_candidate",
    fallback_result: str = "0",
) -> list[str]:
    """从 variables 中读取验证码图片 → OCR识别 → 写入结果变量。

    内部调用公共方法 recognize_captcha()。
    首候选 = 加法结果（最常见验证码类型），然后是减法、乘法。

    Args:
        variables: SmartAPI 变量管理器
        image_var: 图片变量名
        result_var: 结果变量名
        candidates_var: 候选列表变量名（JSON字符串）
        fallback_result: OCR失败时的兜底值

    Returns:
        候选结果列表
    """
    image_content = decode_base64_image(variables.get(image_var))
    candidate_list = recognize_captcha(image_content)
    captcha_result = candidate_list[0] if candidate_list else fallback_result

    variables.set_step_vars(
        {
            result_var: captcha_result,
            candidates_var: json.dumps(candidate_list, ensure_ascii=False),
        }
    )
    return candidate_list


# ── 便捷流程：获取验证码 + OCR 一体化 ────────────────────────


def _save_debug_image(img_base64: str, filename: str, debug_dir: str = "captcha_debug") -> None:
    """保存验证码调试图片到本地目录。"""
    import os as _os
    try:
        _os.makedirs(debug_dir, exist_ok=True)
        filepath = _os.path.join(debug_dir, filename)
        with open(filepath, "wb") as f:
            f.write(decode_base64_image(img_base64))
        print(f"[captcha] 调试图片已保存: {filepath}", flush=True)
    except Exception:
        pass  # 保存失败不影响主流程


def captcha_retry_setup(
    variables: Any,
    base_url: str,
    captcha_api_path: str = "/api/getCaptchaImage",
    max_fetch: int = 0,
    candidates_per_image: int = 0,
    candidates_var: str = "captcha_all_candidate",
    result_var: str = "captcha_result",
    image_var: str = "captcha_base64",
    uuid_var: str = "captcha_uuid",
    fetch_count_var: str = "captcha_fetch_count",
    img_field: str = "data.img",
    uuid_field: str = "data.uuid",
    save_debug: bool = True,
    debug_dir: str = "captcha_debug",
) -> None:
    """验证码获取 + OCR识别 + 候选遍历重试 的完整一体化流程。

    **核心优化**：同一张验证码图片 OCR 产生的多个候选结果，会依次尝试后再获取新验证码，
    大幅提升验证码识别成功率。

    流程（每次重试时调用）：
        1. 如果上一次 OCR 还有未尝试的候选 → 使用下一个候选（不重新获取验证码）
        2. 候选耗尽或首次调用 → 重新获取验证码 → OCR → 重置候选遍历

    专门设计用于 YAML 测试用例的 setup_script 中，一行调用即可：

        from common.captcha_utils import captcha_retry_setup
        captcha_retry_setup(variables, base_url="https://xxx.com")

    Args:
        variables: SmartAPI 变量管理器（setup_script 自动注入）
        base_url: 服务根地址，用于重新获取验证码
        captcha_api_path: 获取验证码图片的接口路径
        max_fetch: 最多重新获取验证码的次数（0 表示无限次，由步骤 retry 控制上限）
        candidates_per_image: 每张验证码最多尝试的候选数（0=全部尝试）
        candidates_var: 候选列表变量名
        result_var: 当前验证码结果变量名
        image_var: 验证码图片变量名
        uuid_var: 验证码UUID变量名
        fetch_count_var: 已获取次数变量名
        img_field: 响应中图片字段路径（点号分隔），如 'data.img'
        uuid_field: 响应中UUID字段路径（点号分隔），如 'data.uuid'
        save_debug: 是否保存调试图片（默认 True）
        debug_dir: 调试图片保存目录
    """
    import time as _time

    fetch_count = int(variables.get(fetch_count_var, 0))
    retry_idx_key = "captcha_retry_index"

    # ── 第一优先：尝试上一次 OCR 的剩余候选 ──
    all_candidates_json = variables.get(candidates_var, "[]")
    retry_index = int(variables.get(retry_idx_key, 0))

    try:
        all_candidates: list[str] = json.loads(all_candidates_json) if all_candidates_json else []
    except (json.JSONDecodeError, TypeError):
        all_candidates = []

    # 限制每张图片的候选尝试数
    max_cand = candidates_per_image if candidates_per_image > 0 else len(all_candidates)

    if all_candidates and retry_index < len(all_candidates) and retry_index < max_cand:
        next_result = all_candidates[retry_index]
        print(
            f"[captcha] 🔄 候选遍历 [{retry_index + 1}/{min(len(all_candidates), max_cand)}]: "
            f"尝试 code={next_result}, uuid=...{str(variables.get(uuid_var, ''))[-6:]}",
            flush=True,
        )
        variables.set_step_vars({
            result_var: next_result,
            retry_idx_key: retry_index + 1,
        })
        return

    # ── 候选耗尽或首次调用 → 重新获取验证码 ──
    if max_fetch > 0 and fetch_count >= max_fetch:
        return

    try:
        img_val, _ = fetch_captcha_image(
            variables,
            base_url,
            captcha_api_path=captcha_api_path,
            image_var=image_var,
            uuid_var=uuid_var,
            img_field=img_field,
            uuid_field=uuid_field,
        )
    except Exception as e:
        print(f"[captcha] ❌ 获取验证码失败: {e}", flush=True)
        variables.set_step_vars({
            result_var: "0",
            candidates_var: json.dumps([]),
            fetch_count_var: fetch_count + 1,
            retry_idx_key: 0,
        })
        return

    if not img_val:
        print("[captcha] ⚠️ 验证码图片为空", flush=True)
        variables.set_step_vars({
            result_var: "0",
            candidates_var: json.dumps([]),
            fetch_count_var: fetch_count + 1,
            retry_idx_key: 0,
        })
        return

    # ── OCR 识别 + 保存调试图片 ──
    if save_debug:
        _save_debug_image(
            img_val,
            f"captcha_{fetch_count}_{_time.strftime('%H%M%S')}.png",
            debug_dir=debug_dir,
        )

    try:
        # 先获取原始 OCR 文本用于日志
        img_bytes = decode_base64_image(img_val)
        raw_text = _ocr_raw(img_bytes)
        enhanced = _enhance_ocr_result(raw_text)
        print(f"[captcha] 📷 OCR原始: '{raw_text}' → 增强: '{enhanced}'", flush=True)

        # 完整 OCR + 写入变量
        candidates = set_math_captcha_vars(
            variables,
            image_var=image_var,
            result_var=result_var,
            candidates_var=candidates_var,
        )
        print(f"[captcha] ✅ 候选结果 ({len(candidates)}个): {candidates[:8]}{'...' if len(candidates) > 8 else ''}", flush=True)

        # 重置候选索引（candidates[0] 已在 set_math_captcha_vars 中设置到 result_var）
        if len(candidates) > 1:
            variables.set_step_vars({retry_idx_key: 1})  # 下次从 candidates[1] 开始
        else:
            variables.set_step_vars({retry_idx_key: len(candidates)})

    except Exception as e:
        print(f"[captcha] ❌ OCR识别异常: {e}", flush=True)
        variables.set_step_vars({
            result_var: DEFAULT_MATH_CAPTCHA_CANDIDATES[0],
            candidates_var: json.dumps(DEFAULT_MATH_CAPTCHA_CANDIDATES),
            retry_idx_key: 1,
        })

    variables.set_step_vars({fetch_count_var: fetch_count + 1})
