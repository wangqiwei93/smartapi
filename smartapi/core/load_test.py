"""轻量级接口压测引擎

基于 TestExecutor 复用现有用例执行能力，通过多线程模拟并发用户，
统计 QPS、延迟分布（平均/中位/P95/P99）、成功率等指标，并输出
JSON 数据与自包含 HTML 报告。

使用方式（Python API）::

    from smartapi.core.load_test import LoadTestConfig, run_load_test, save_load_test_report

    result = run_load_test(LoadTestConfig(
        case_file="testcases/api_demo.yaml",
        environment="dev",
        concurrency=20,
        duration=30.0,
        rps=100,
    ))
    save_load_test_report(result, Path("reports"))
"""

from __future__ import annotations

import json
import math
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from statistics import mean
from typing import Any, Callable, Optional

from loguru import logger

from smartapi.core.executor import TestExecutor
from smartapi.core.models import TestCaseResult
from smartapi.core.parser import TestCaseParser, ParserError
from smartapi.core.request_detail import CaptureConfig, RequestDetail, RequestDetailCollector
from smartapi.core.variables import VariableManager


# ================================================================
# 配置与数据结构
# ================================================================


@dataclass
class LoadTestConfig:
    """压测配置"""

    case_file: str  # 用例文件路径（相对或绝对）
    environment: Optional[str] = None  # 环境名称（environments/ 下的 yaml 文件名，不含扩展名）
    base_url: Optional[str] = None  # 覆盖 base_url（优先级高于环境与用例）
    concurrency: int = 10  # 并发线程数（虚拟用户数）
    duration: Optional[float] = None  # 压测持续秒数（与 total_requests 二选一）
    total_requests: Optional[int] = None  # 总请求数（与 duration 二选一）
    rps: Optional[float] = None  # 全局每秒请求数上限（None 表示不限制）
    ramp_up: float = 0.0  # 渐变秒数，从 0 逐渐增至满并发
    timeout: float = 30.0  # 单请求超时（秒）
    capture: CaptureConfig = field(default_factory=CaptureConfig)  # 请求详情采集配置

    def validate(self):
        """校验配置合法性"""
        if not self.case_file:
            raise ValueError("case_file 不能为空")
        if self.concurrency < 1:
            raise ValueError(f"concurrency 必须 >= 1，当前为 {self.concurrency}")
        if self.duration is None and self.total_requests is None:
            raise ValueError("duration 与 total_requests 至少指定一个")
        if self.duration is not None and self.duration <= 0:
            raise ValueError(f"duration 必须 > 0，当前为 {self.duration}")
        if self.total_requests is not None and self.total_requests <= 0:
            raise ValueError(f"total_requests 必须 > 0，当前为 {self.total_requests}")
        if self.rps is not None and self.rps <= 0:
            raise ValueError(f"rps 必须 > 0，当前为 {self.rps}")
        if self.ramp_up < 0:
            raise ValueError(f"ramp_up 不能为负，当前为 {self.ramp_up}")
        self.capture.validate_capture()

    def to_dict(self) -> dict:
        return {
            "case_file": self.case_file,
            "environment": self.environment,
            "base_url": self.base_url,
            "concurrency": self.concurrency,
            "duration": self.duration,
            "total_requests": self.total_requests,
            "rps": self.rps,
            "ramp_up": self.ramp_up,
            "timeout": self.timeout,
            "capture": self.capture.model_dump(),
        }


@dataclass
class Sample:
    """单次迭代样本"""

    elapsed_sec: float  # 相对压测开始的时间（秒）
    latency: float  # 耗时（毫秒）
    success: bool  # 是否通过
    status_code: Optional[int] = None  # HTTP 状态码
    error: str = ""  # 失败原因
    request_details: Optional[list[RequestDetail]] = None  # 请求详情（按采集粒度决定是否存在）


class LoadTestResult:
    """压测结果：收集样本并计算统计指标"""

    def __init__(self, config: LoadTestConfig):
        self.config = config
        self.samples: list[Sample] = []
        self.started_at: float = time.time()
        self.finished_at: Optional[float] = None
        self._lock = threading.Lock()
        self.collector = RequestDetailCollector(config.capture)

    # ---------- 采集 ----------

    def add_sample(self, sample: Sample):
        with self._lock:
            self.samples.append(sample)

    # ---------- 基础统计 ----------

    @property
    def total(self) -> int:
        return len(self.samples)

    @property
    def success_count(self) -> int:
        return sum(1 for s in self.samples if s.success)

    @property
    def failed_count(self) -> int:
        return self.total - self.success_count

    @property
    def success_rate(self) -> float:
        return round(self.success_count / self.total * 100, 2) if self.total else 0.0

    @property
    def duration(self) -> float:
        end = self.finished_at or time.time()
        return max(end - self.started_at, 1e-6)

    @property
    def qps(self) -> float:
        return round(self.total / self.duration, 2)

    def _latencies(self) -> list[float]:
        return sorted(s.latency for s in self.samples)

    def percentile(self, p: float) -> float:
        """计算延迟分位数（毫秒）"""
        lat = self._latencies()
        if not lat:
            return 0.0
        if p <= 0:
            return round(lat[0], 2)
        if p >= 100:
            return round(lat[-1], 2)
        k = (len(lat) - 1) * (p / 100.0)
        f = math.floor(k)
        c = math.ceil(k)
        if f == c:
            return round(lat[f], 2)
        return round(lat[f] + (lat[c] - lat[f]) * (k - f), 2)

    @property
    def latency_min(self) -> float:
        return round(min((s.latency for s in self.samples), default=0.0), 2)

    @property
    def latency_max(self) -> float:
        return round(max((s.latency for s in self.samples), default=0.0), 2)

    @property
    def latency_avg(self) -> float:
        return round(mean(s.latency for s in self.samples), 2) if self.samples else 0.0

    def status_code_dist(self) -> dict[str, int]:
        dist: dict[str, int] = {}
        for s in self.samples:
            key = str(s.status_code) if s.status_code else ("error" if not s.success else "unknown")
            dist[key] = dist.get(key, 0) + 1
        return dict(sorted(dist.items()))

    def per_second(self) -> list[dict]:
        """按秒聚合，用于 QPS 曲线"""
        buckets: dict[int, dict] = {}
        for s in self.samples:
            sec = int(s.elapsed_sec)
            b = buckets.setdefault(sec, {"count": 0, "success": 0, "failed": 0})
            b["count"] += 1
            if s.success:
                b["success"] += 1
            else:
                b["failed"] += 1
        if not buckets:
            return []
        max_sec = max(buckets)
        result = []
        for sec in range(max_sec + 1):
            b = buckets.get(sec, {"count": 0, "success": 0, "failed": 0})
            result.append({"sec": sec, "count": b["count"], "success": b["success"], "failed": b["failed"]})
        return result

    # ---------- 输出 ----------

    def summary(self) -> dict:
        """核心统计摘要（供实时进度/轮询使用）"""
        return {
            "duration": round(self.duration, 3),
            "total_requests": self.total,
            "success_count": self.success_count,
            "failed_count": self.failed_count,
            "success_rate": self.success_rate,
            "qps": self.qps,
            "latency": {
                "min": self.latency_min,
                "avg": self.latency_avg,
                "median": self.percentile(50),
                "p95": self.percentile(95),
                "p99": self.percentile(99),
                "max": self.latency_max,
            },
        }

    def to_dict(self) -> dict:
        return {
            "config": self.config.to_dict(),
            "started_at": datetime.fromtimestamp(self.started_at).strftime("%Y-%m-%d %H:%M:%S"),
            "finished_at": (
                datetime.fromtimestamp(self.finished_at).strftime("%Y-%m-%d %H:%M:%S")
                if self.finished_at
                else None
            ),
            "duration": round(self.duration, 3),
            **self.summary(),
            "status_codes": self.status_code_dist(),
            "per_second": self.per_second(),
            "samples": [
                {
                    "elapsed_sec": round(s.elapsed_sec, 3),
                    "latency": round(s.latency, 2),
                    "success": s.success,
                    "status_code": s.status_code,
                    "error": s.error,
                    **(
                        {"request_details": [d.model_dump() for d in s.request_details]}
                        if s.request_details
                        else {}
                    ),
                }
                for s in self.samples
            ],
        }


# ================================================================
# 压测引擎
# ================================================================


def _last_status_code(case_result: TestCaseResult) -> Optional[int]:
    """取用例最后一个有状态码的步骤状态码"""
    for sr in reversed(case_result.step_results):
        if sr.status_code:
            return sr.status_code
    return None


def _load_env_config(env_dir: Path, environment: str) -> tuple[dict, Optional[str]]:
    """按环境名加载 environments/<name>.yaml，返回 (variables, base_url)"""
    for ext in (".yaml", ".yml"):
        env_path = env_dir / f"{environment}{ext}"
        if env_path.exists():
            try:
                env_config = TestCaseParser.load_environment(env_path)
                return env_config.variables or {}, env_config.base_url
            except Exception as e:  # noqa: BLE001 - 环境解析失败降级为无环境
                logger.warning(f"加载环境 {environment} 失败: {e}")
                return {}, None
    raise ParserError(f"环境配置不存在: {environment}（查找于 {env_dir}）")


def _resolve_case_file(case_file: str, testcase_dir: Optional[Path] = None) -> Path:
    """定位用例文件：优先按 testcase_dir 相对解析，其次按原路径"""
    p = Path(case_file)
    if p.exists():
        return p
    if testcase_dir and (testcase_dir / p).exists():
        return testcase_dir / p
    raise ParserError(f"用例文件不存在: {case_file}")


def run_load_test(
    config: LoadTestConfig,
    progress_callback: Optional[Callable[[dict], None]] = None,
    testcase_dir: Optional[Path] = None,
    env_dir: Optional[Path] = None,
    stop_event: Optional[threading.Event] = None,
) -> LoadTestResult:
    """运行压测

    :param config: 压测配置
    :param progress_callback: 进度回调，每完成约 200 个样本或每 0.5 秒触发一次，参数为 summary dict
    :param testcase_dir: 用例根目录（Web 模式下传 app_state.testcase_dir）
    :param env_dir: 环境配置目录（Web 模式下传 app_state.env_dir）
    """
    config.validate()

    # 1. 解析用例（支持单用例 steps / 套件 test_cases，套件默认压测第一个用例）
    case_path = _resolve_case_file(config.case_file, testcase_dir)
    data = TestCaseParser.load_file(case_path)
    suite_vars: dict = {}
    if "test_cases" in data:
        suite = TestCaseParser.parse_test_suite(data)
        if not suite.test_cases:
            raise ParserError("测试集中没有用例")
        test_case = suite.test_cases[0]
        suite_vars = suite.variables or {}
    elif "steps" in data:
        test_case = TestCaseParser.parse_test_case(data)
    else:
        raise ParserError("用例文件格式无法识别：需包含 steps 或 test_cases")

    logger.info(
        f"▶ 压测启动: {test_case.name} | 并发={config.concurrency} | "
        f"时长={config.duration or '-'}s | 总数={config.total_requests or '-'} | "
        f"RPS={config.rps or '不限'} | ramp-up={config.ramp_up}s"
    )

    # 2. 加载环境变量与 base_url
    env_vars: dict = {}
    base_url = config.base_url or test_case.base_url or ""
    if config.environment:
        env_vars, env_base_url = _load_env_config(env_dir or Path("environments"), config.environment)
        if not base_url and env_base_url:
            base_url = env_base_url

    # 3. 启动并发 worker
    result = LoadTestResult(config)
    stop_event = stop_event or threading.Event()
    request_counter = 0
    counter_lock = threading.Lock()
    rate_lock = threading.Lock()
    next_allow = time.monotonic()
    last_progress_time = time.monotonic()

    def worker(idx: int):
        nonlocal next_allow, request_counter, last_progress_time

        # ramp-up：按索引均匀错峰启动
        if config.ramp_up > 0 and idx > 0:
            stop_event.wait(config.ramp_up * idx / max(config.concurrency, 1))

        # 每个 worker 使用独立的变量管理与执行器（executor 内部状态非线程安全）
        vm = VariableManager()
        vm.set_env_vars(env_vars)
        if suite_vars:
            vm.set_global_vars(suite_vars)
        executor = TestExecutor(variable_manager=vm, base_url=base_url or "", timeout=config.timeout)
        try:
            while not stop_event.is_set():
                # RPS 全局限流（令牌桶：每 1/rps 秒放行一次）
                if config.rps:
                    with rate_lock:
                        now = time.monotonic()
                        wait = next_allow - now
                        if wait > 0:
                            stop_event.wait(wait)
                            next_allow += 1 / config.rps
                        else:
                            next_allow = now + 1 / config.rps

                # 总请求数配额（线程安全计数）
                if config.total_requests is not None:
                    with counter_lock:
                        if request_counter >= config.total_requests:
                            break
                        request_counter += 1

                start = time.perf_counter()
                try:
                    case_result = executor.execute_test_case(test_case)
                    details = result.collector.collect(case_result)
                    sample = Sample(
                        elapsed_sec=time.time() - result.started_at,
                        latency=(time.perf_counter() - start) * 1000,
                        success=case_result.success,
                        status_code=_last_status_code(case_result),
                        request_details=details,
                    )
                except Exception as e:  # noqa: BLE001 - 单次迭代失败不影响整体
                    sample = Sample(
                        elapsed_sec=time.time() - result.started_at,
                        latency=(time.perf_counter() - start) * 1000,
                        success=False,
                        status_code=None,
                        error=str(e),
                    )
                result.add_sample(sample)

                # 进度回调（节流：每 0.5 秒或每 200 样本）
                if progress_callback:
                    now = time.monotonic()
                    if now - last_progress_time >= 0.5 or result.total % 200 == 0:
                        last_progress_time = now
                        try:
                            progress_callback(result.summary())
                        except Exception:  # noqa: BLE001 - 回调异常不影响压测
                            pass
        finally:
            executor.close()

    threads = [
        threading.Thread(target=worker, args=(i,), daemon=True, name=f"load-worker-{i}")
        for i in range(config.concurrency)
    ]
    for t in threads:
        t.start()

    # 4. 时长模式：到时后通知 worker 停止；请求数模式：等待自然结束
    if config.duration is not None:
        stop_event.wait(config.duration)
        stop_event.set()
    for t in threads:
        t.join()

    result.finished_at = time.time()

    logger.info(
        f"◼ 压测结束: 请求={result.total} 成功={result.success_count} "
        f"失败={result.failed_count} QPS={result.qps} "
        f"平均={result.latency_avg}ms P95={result.percentile(95)}ms"
    )
    return result


# ================================================================
# 报告输出
# ================================================================


def save_load_test_report(
    result: LoadTestResult,
    report_dir: Path,
    task_id: Optional[str] = None,
    samples: Optional[list[dict[str, Any]]] = None,
) -> Path:
    """保存压测报告到 reports/load_test_<时间戳>/，返回目录路径

    - result.json 仅保存汇总数据（不含 samples），避免上万条样本导致文件过大；
    - samples 单独写入 samples.json，作为数据库不可用时请求详情分页的兜底；
    - report.html 注入 task_id，请求详情通过后端 API 分页加载（服务端筛选/排序）。
    """
    out_dir = report_dir / f"load_test_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    out_dir.mkdir(parents=True, exist_ok=True)
    data = result.to_dict()
    if samples is None:
        samples = data.pop("samples", [])
    else:
        data.pop("samples", None)
    if task_id:
        data["task_id"] = task_id
    (out_dir / "result.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out_dir / "samples.json").write_text(
        json.dumps(samples, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out_dir / "report.html").write_text(
        render_load_test_report_html(result.to_dict(), task_id=task_id), encoding="utf-8"
    )
    logger.info(f"压测报告已保存: {out_dir}")
    return out_dir


def render_load_test_report_html(
    data: dict[str, Any],
    task_id: Optional[str] = None,
    inline_samples: Optional[list[dict[str, Any]]] = None,
) -> str:
    """从压测结果 dict（result.json 内容）渲染自包含 HTML 报告（内联 SVG 图表，无外部依赖）

    - 默认（在线版）：请求详情通过后端 API /api/v1/reports/load-test-samples 分页加载，
      避免一次性加载上万条样本导致页面卡顿；
    - 传入 inline_samples（完整版）：全部请求详情内联进 HTML，前端本地筛选/排序/分页，
      下载后离线打开也能查看完整请求详情。
    """
    s = data  # result.json 已包含 summary 全部字段
    per_sec = data.get("per_second") or []
    status_codes = data.get("status_codes") or {}
    cfg = data.get("config") or {}
    if not isinstance(cfg, dict):
        cfg = getattr(cfg, "to_dict", lambda: {})()
    capture_cfg = cfg.get("capture") or {}
    if not isinstance(capture_cfg, dict):
        capture_cfg = getattr(capture_cfg, "model_dump", lambda: {})()
    case_file = cfg.get("case_file") or "-"
    environment = cfg.get("environment") or "默认"
    concurrency = cfg.get("concurrency") or "-"
    duration = cfg.get("duration") or "-"
    total_requests = cfg.get("total_requests") or "-"
    rps = cfg.get("rps") or "不限"
    task_id_json = json.dumps(task_id, ensure_ascii=False)
    capture_cfg_json = json.dumps(
        {
            "page_size": capture_cfg.get("page_size", 100),
            "max_body_length": capture_cfg.get("max_body_length", 1048576),
        },
        ensure_ascii=False,
    )
    # 完整版：内联全部请求详情样本（转义 </script> 防止提前闭合）
    samples_json = "null"
    if inline_samples is not None:
        samples_json = json.dumps(inline_samples, ensure_ascii=False).replace("</", "<\\/")

    # QPS 曲线 SVG
    chart_width, chart_height = 900, 240
    svg_parts = []
    if per_sec:
        max_count = max(b["count"] for b in per_sec) or 1
        step = (chart_width - 40) / max(len(per_sec) - 1, 1)
        points_qps, points_ok = [], []
        for i, b in enumerate(per_sec):
            x = 40 + i * step
            y_qps = chart_height - 30 - (b["count"] / max_count) * (chart_height - 50)
            y_ok = chart_height - 30 - (b["success"] / max_count) * (chart_height - 50)
            points_qps.append(f"{x:.1f},{y_qps:.1f}")
            points_ok.append(f"{x:.1f},{y_ok:.1f}")
        # 网格
        for g in range(5):
            y = 30 + g * ((chart_height - 50) / 4)
            svg_parts.append(
                f'<line x1="40" y1="{y:.0f}" x2="{chart_width - 10}" y2="{y:.0f}" '
                f'stroke="#e5e7eb" stroke-width="1"/>'
            )
            svg_parts.append(
                f'<text x="10" y="{y + 4:.0f}" font-size="10" fill="#9ca3af">'
                f'{round(max_count * (1 - g / 4))}</text>'
            )
        svg_parts.append(
            f'<polyline points="{" ".join(points_qps)}" fill="none" stroke="#6366f1" '
            f'stroke-width="2" stroke-linejoin="round"/>'
        )
        svg_parts.append(
            f'<polyline points="{" ".join(points_ok)}" fill="none" stroke="#22c55e" '
            f'stroke-width="2" stroke-linejoin="round" stroke-dasharray="4 3"/>'
        )
        svg_parts.append(
            f'<text x="40" y="{chart_height - 8}" font-size="10" fill="#9ca3af">'
            f'0s</text>'
        )
        svg_parts.append(
            f'<text x="{chart_width - 60}" y="{chart_height - 8}" font-size="10" fill="#9ca3af">'
            f'{len(per_sec) - 1}s</text>'
        )
        # 图例
        svg_parts.append('<line x1="60" y1="12" x2="90" y2="12" stroke="#6366f1" stroke-width="2"/>')
        svg_parts.append('<text x="96" y="16" font-size="11" fill="#4b5563">总请求/s</text>')
        svg_parts.append('<line x1="160" y1="12" x2="190" y2="12" stroke="#22c55e" stroke-width="2" stroke-dasharray="4 3"/>')
        svg_parts.append('<text x="196" y="16" font-size="11" fill="#4b5563">成功/s</text>')

    status_rows = "".join(
        f"<tr><td>{code}</td><td>{count}</td></tr>" for code, count in status_codes.items()
    ) or "<tr><td colspan='2'>-</td></tr>"

    per_sec_rows = "".join(
        f"<tr><td>{b['sec']}s</td><td>{b['count']}</td><td>{b['success']}</td>"
        f"<td>{b['failed']}</td><td>{round(b['count'] / 1, 1)}</td></tr>"
        for b in per_sec
    )

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<title>压测报告 - {case_file}</title>
<style>
  body {{ font-family: -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif; background: #f3f4f6; margin: 0; padding: 24px; color: #1f2937; }}
  .container {{ max-width: 980px; margin: 0 auto; }}
  h1 {{ font-size: 20px; margin: 0 0 4px; }}
  .sub {{ color: #6b7280; font-size: 13px; margin-bottom: 20px; }}
  .cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px; margin-bottom: 20px; }}
  .card {{ background: #fff; border: 1px solid #e5e7eb; border-radius: 12px; padding: 16px; }}
  .card .value {{ font-size: 22px; font-weight: 700; }}
  .card .label {{ font-size: 12px; color: #6b7280; margin-top: 4px; }}
  .card.green .value {{ color: #16a34a; }} .card.red .value {{ color: #dc2626; }} .card.indigo .value {{ color: #4f46e5; }}
  .panel {{ background: #fff; border: 1px solid #e5e7eb; border-radius: 12px; padding: 20px; margin-bottom: 20px; }}
  .panel h2 {{ font-size: 15px; margin: 0 0 12px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ text-align: left; padding: 8px 10px; border-bottom: 1px solid #f3f4f6; }}
  th {{ color: #6b7280; font-weight: 600; background: #f9fafb; }}
  .two-col {{ display: grid; grid-template-columns: 1fr 1fr; gap: 20px; }}
  .latency-grid {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; }}
  .latency-item {{ background: #f9fafb; border-radius: 8px; padding: 10px; text-align: center; }}
  .latency-item .v {{ font-size: 18px; font-weight: 700; color: #4f46e5; }}
  .latency-item .k {{ font-size: 11px; color: #6b7280; margin-top: 2px; }}
  .filter-bar {{ display: flex; gap: 12px; margin-bottom: 12px; flex-wrap: wrap; align-items: center; }}
  .filter-bar label {{ font-size: 12px; color: #6b7280; }}
  .filter-bar select, .filter-bar input {{ padding: 4px 8px; border: 1px solid #d1d5db; border-radius: 6px; font-size: 13px; }}
  #details-table th {{ cursor: pointer; user-select: none; }}
  #details-table th .sort-ind {{ color: #9ca3af; margin-left: 4px; }}
  #details-table tr.row-failed {{ background: #fef2f2; color: #dc2626; }}
  #details-table tr.row-success {{ background: #fff; }}
  #details-table tr.detail-row {{ background: #f9fafb; }}
  #details-table tr.detail-row td {{ padding: 12px; }}
  .detail-section {{ margin: 8px 0; }}
  .detail-section h4 {{ margin: 8px 0 4px; font-size: 13px; color: #374151; }}
  .detail-section pre {{ background: #1f2937; color: #e5e7eb; padding: 10px; border-radius: 6px; overflow-x: auto; font-size: 12px; max-height: 300px; }}
  .detail-table {{ font-size: 12px; }}
  .detail-table td {{ padding: 4px 8px; }}
  .pager {{ display: flex; gap: 6px; justify-content: center; margin-top: 12px; flex-wrap: wrap; }}
  .pager button {{ padding: 4px 10px; border: 1px solid #d1d5db; border-radius: 6px; background: #fff; cursor: pointer; font-size: 13px; }}
  .pager button.active {{ background: #4f46e5; color: #fff; border-color: #4f46e5; }}
  .pager button:disabled {{ opacity: 0.5; cursor: not-allowed; }}
  #details-empty {{ color: #6b7280; text-align: center; padding: 20px; }}
</style>
</head>
<body>
<div class="container">
  <h1>接口压测报告</h1>
  <div class="sub">用例: {case_file} ｜ 环境: {environment} ｜ 并发: {concurrency}
    ｜ 时长: {duration}s / 总数: {total_requests} ｜ RPS: {rps}
    ｜ 生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</div>

  <div class="cards">
    <div class="card indigo"><div class="value">{s['total_requests']}</div><div class="label">总请求数</div></div>
    <div class="card green"><div class="value">{s['success_count']}</div><div class="label">成功</div></div>
    <div class="card red"><div class="value">{s['failed_count']}</div><div class="label">失败</div></div>
    <div class="card green"><div class="value">{s['success_rate']}%</div><div class="label">成功率</div></div>
    <div class="card indigo"><div class="value">{s['qps']}</div><div class="label">QPS</div></div>
    <div class="card"><div class="value">{s['duration']}s</div><div class="label">压测时长</div></div>
  </div>

  <div class="panel">
    <h2>延迟分布（ms）</h2>
    <div class="latency-grid">
      <div class="latency-item"><div class="v">{s['latency']['min']}</div><div class="k">最小</div></div>
      <div class="latency-item"><div class="v">{s['latency']['avg']}</div><div class="k">平均</div></div>
      <div class="latency-item"><div class="v">{s['latency']['median']}</div><div class="k">中位数</div></div>
      <div class="latency-item"><div class="v">{s['latency']['p95']}</div><div class="k">P95</div></div>
      <div class="latency-item"><div class="v">{s['latency']['p99']}</div><div class="k">P99</div></div>
      <div class="latency-item"><div class="v">{s['latency']['max']}</div><div class="k">最大</div></div>
    </div>
  </div>

  <div class="panel">
    <h2>QPS 曲线（每秒请求数）</h2>
    <svg viewBox="0 0 {chart_width} {chart_height}" width="100%" height="{chart_height}" xmlns="http://www.w3.org/2000/svg">
      {''.join(svg_parts)}
    </svg>
  </div>

  <div class="two-col">
    <div class="panel">
      <h2>状态码分布</h2>
      <table><tr><th>状态码</th><th>次数</th></tr>{status_rows}</table>
    </div>
    <div class="panel">
      <h2>每秒明细</h2>
      <table><tr><th>秒</th><th>请求</th><th>成功</th><th>失败</th><th>QPS</th></tr>{per_sec_rows}</table>
    </div>
  </div>

  <div class="panel" id="request-details-panel">
    <h2>请求详情</h2>
    <div id="inline-tag" style="display:none;font-size:12px;color:#4f46e5;margin-bottom:8px;"></div>
    <div class="filter-bar">
      <label>结果
        <select id="filter-result">
          <option value="">全部</option>
          <option value="true">成功</option>
          <option value="false">失败</option>
        </select>
      </label>
      <label>状态码 <input id="filter-status" type="text" placeholder="如 200" style="width:60px;"/></label>
      <label>步骤 <input id="filter-step" type="text" placeholder="步骤名称" style="width:100px;"/></label>
      <label>耗时≥(ms) <input id="filter-latency" type="number" placeholder="0" style="width:70px;"/></label>
      <label>每页
        <select id="page-size-select">
          <option value="10">10 条</option>
          <option value="50">50 条</option>
          <option value="100">100 条</option>
          <option value="200">200 条</option>
        </select>
      </label>
    </div>
    <div id="details-empty" style="display:none;">本次压测未采集请求详情</div>
    <table id="details-table">
      <thead>
        <tr>
          <th data-sort="index">序号</th>
          <th data-sort="elapsed_sec">相对时间(s)</th>
          <th>步骤</th>
          <th>方法</th>
          <th>URL</th>
          <th data-sort="status_code">状态码</th>
          <th data-sort="latency">耗时(ms)</th>
          <th data-sort="success">结果</th>
        </tr>
      </thead>
      <tbody id="details-tbody"></tbody>
    </table>
    <div class="pager" id="details-pager"></div>
  </div>
</div>
<script>window.__TASK_ID__ = {task_id_json};</script>
<script>window.__SAMPLES__ = {samples_json};</script>
<script>window.__REQUEST_DETAILS__ = {samples_json};</script>
<script>window.__CAPTURE_CONFIG__ = {capture_cfg_json};</script>
<script>
(function() {{
  var taskId = window.__TASK_ID__ || '';
  var inlineSamples = window.__SAMPLES__;
  var cfg = window.__CAPTURE_CONFIG__ || {{page_size: 10, max_body_length: 1048576}};
  var pageSize = cfg.page_size || 10;
  var maxBodyLen = cfg.max_body_length || 1048576;
  var tbody = document.getElementById('details-tbody');
  var emptyEl = document.getElementById('details-empty');
  var pagerEl = document.getElementById('details-pager');
  var tableEl = document.getElementById('details-table');
  var inlineTagEl = document.getElementById('inline-tag');
  var state = {{page: 1, sortKey: null, sortDir: 1, expandedRow: null, total: 0, items: []}};

  function getStepInfo(sample) {{
    if (sample.request_details && sample.request_details.length > 0) {{
      var s = sample.request_details[0];
      return {{step: s.step_name, method: s.request_method || '-', url: s.request_url || '-'}};
    }}
    return {{step: '-', method: '-', url: '-'}};
  }}

  // 服务端分页查询：筛选/排序均提交后端，避免一次性加载上万条样本
  function apiUrl() {{
    var p = ['task_id=' + encodeURIComponent(taskId), 'page=' + state.page, 'page_size=' + pageSize];
    var fr = document.getElementById('filter-result').value;
    if (fr) p.push('success=' + fr);
    var fs = document.getElementById('filter-status').value.trim();
    if (fs) p.push('status_code=' + encodeURIComponent(fs));
    var fstep = document.getElementById('filter-step').value.trim();
    if (fstep) p.push('step=' + encodeURIComponent(fstep));
    var flat = parseFloat(document.getElementById('filter-latency').value) || 0;
    if (flat) p.push('min_latency=' + flat);
    if (state.sortKey) p.push('sort=' + state.sortKey + '&order=' + (state.sortDir > 0 ? 'asc' : 'desc'));
    return '/api/v1/reports/load-test-samples?' + p.join('&');
  }}

  // 本地渲染（完整版报告：样本已内联进 HTML，离线也能查看/筛选/排序/分页）
  function loadLocalPage() {{
    var items = inlineSamples.slice();
    var fr = document.getElementById('filter-result').value;
    if (fr === 'true' || fr === 'false') {{
      var flag = (fr === 'true');
      items = items.filter(function(x) {{ return Boolean(x.success) === flag; }});
    }}
    var fs = document.getElementById('filter-status').value.trim();
    if (fs) items = items.filter(function(x) {{ return String(x.status_code) === fs; }});
    var fstep = document.getElementById('filter-step').value.trim();
    if (fstep) {{
      var kw = fstep.toLowerCase();
      items = items.filter(function(x) {{
        return String(getStepInfo(x).step).toLowerCase().indexOf(kw) !== -1;
      }});
    }}
    var flat = parseFloat(document.getElementById('filter-latency').value) || 0;
    if (flat) items = items.filter(function(x) {{ return parseFloat(x.latency || 0) >= flat; }});
    if (state.sortKey) {{
      var key = state.sortKey, dir = state.sortDir;
      items.sort(function(a, b) {{
        var va, vb;
        if (key === 'seq') {{ va = parseInt(a.seq, 10) || 0; vb = parseInt(b.seq, 10) || 0; }}
        else if (key === 'status_code') {{ va = String(a.status_code || ''); vb = String(b.status_code || ''); }}
        else if (key === 'success') {{ va = a.success ? 1 : 0; vb = b.success ? 1 : 0; }}
        else {{ va = parseFloat(a[key] || 0); vb = parseFloat(b[key] || 0); }}
        if (typeof va === 'string') {{ return (va < vb ? -1 : va > vb ? 1 : 0) * dir; }}
        return (va - vb) * dir;
      }});
    }}
    state.total = items.length;
    var totalPages = Math.max(1, Math.ceil(state.total / pageSize));
    if (state.page > totalPages) state.page = totalPages;
    var start = (state.page - 1) * pageSize;
    state.items = items.slice(start, start + pageSize);
    state.expandedRow = null;
    render();
  }}

  function loadPage() {{
    if (inlineSamples && Array.isArray(inlineSamples)) {{
      loadLocalPage();
      return;
    }}
    if (!taskId) {{
      emptyEl.style.display = 'block';
      emptyEl.textContent = '该报告未关联压测任务，无法加载请求详情';
      tableEl.style.display = 'none';
      return;
    }}
    fetch(apiUrl())
      .then(function(r) {{ return r.json(); }})
      .then(function(res) {{
        state.total = res.total || 0;
        state.items = res.items || [];
        state.expandedRow = null;
        render();
      }})
      .catch(function() {{
        emptyEl.style.display = 'block';
        emptyEl.textContent = '请求详情加载失败，请确认后端服务可用';
        tableEl.style.display = 'none';
      }});
  }}

  function escapeHtml(s) {{
    if (s === null || s === undefined) return '';
    return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
  }}

  function formatBody(body) {{
    if (body === null || body === undefined) return '<pre>-</pre>';
    var str = (typeof body === 'string') ? body : JSON.stringify(body, null, 2);
    if (str.length > maxBodyLen) {{
      str = str.substring(0, maxBodyLen) + '\\n...[内容过大已截断，完整内容见 result.json]';
    }}
    return '<pre>' + escapeHtml(str) + '</pre>';
  }}

  function renderHeaders(headers) {{
    if (!headers || Object.keys(headers).length === 0) return '<div style="color:#9ca3af;">-</div>';
    var rows = Object.keys(headers).map(function(k) {{
      return '<tr><td>' + escapeHtml(k) + '</td><td>' + escapeHtml(headers[k]) + '</td></tr>';
    }}).join('');
    return '<table class="detail-table"><tr><th>键</th><th>值</th></tr>' + rows + '</table>';
  }}

  function renderAsserts(asserts) {{
    if (!asserts || asserts.length === 0) return '<div style="color:#9ca3af;">无断言</div>';
    var rows = asserts.map(function(a) {{
      return '<tr><td>' + escapeHtml(a.target) + '</td><td>' + escapeHtml(a.operator) + '</td>'
        + '<td>' + escapeHtml(JSON.stringify(a.expected)) + '</td>'
        + '<td>' + escapeHtml(JSON.stringify(a.actual)) + '</td>'
        + '<td>' + (a.passed ? '✓' : '✗') + '</td></tr>';
    }}).join('');
    return '<table class="detail-table"><tr><th>目标</th><th>运算符</th><th>期望</th><th>实际</th><th>结果</th></tr>' + rows + '</table>';
  }}

  function renderDetailRow(sample) {{
    if (!sample.request_details || sample.request_details.length === 0) {{
      return '<tr class="detail-row"><td colspan="8" style="color:#9ca3af;text-align:center;">该样本未采集详情</td></tr>';
    }}
    var html = '<tr class="detail-row"><td colspan="8">';
    sample.request_details.forEach(function(d) {{
      html += '<div class="detail-section"><h4>步骤 ' + d.step_index + ': ' + escapeHtml(d.step_name) + '</h4>';
      html += '<div><strong>方法:</strong> ' + escapeHtml(d.request_method || '-') + '  <strong>URL:</strong> ' + escapeHtml(d.request_url || '-') + '  <strong>状态码:</strong> ' + escapeHtml(d.status_code || '-');
      if (d.error) html += '  <strong>错误:</strong> <span style="color:#dc2626;">' + escapeHtml(d.error) + '</span>';
      html += '</div>';
      html += '<div><strong>请求头</strong></div>' + renderHeaders(d.request_headers);
      html += '<div><strong>请求体</strong></div>' + formatBody(d.request_body);
      html += '<div><strong>响应头</strong></div>' + renderHeaders(d.response_headers);
      html += '<div><strong>响应体</strong></div>' + formatBody(d.response_body);
      html += '<div><strong>断言结果</strong></div>' + renderAsserts(d.assert_results);
      html += '</div>';
    }});
    html += '</td></tr>';
    return html;
  }}

  function render() {{
    tbody.innerHTML = '';
    pagerEl.innerHTML = '';
    if (state.total === 0) {{
      emptyEl.style.display = 'block';
      emptyEl.textContent = '没有符合筛选条件的请求详情';
      tableEl.style.display = 'none';
      return;
    }}
    emptyEl.style.display = 'none';
    tableEl.style.display = '';
    var start = (state.page - 1) * pageSize;
    state.items.forEach(function(s, idx) {{
      var i = start + idx;
      var info = getStepInfo(s);
      var rowClass = s.success ? 'row-success' : 'row-failed';
      var resultText = s.success ? '成功' : '失败';
      var tr = document.createElement('tr');
      tr.className = rowClass;
      tr.dataset.idx = idx;
      tr.innerHTML = '<td>' + (i + 1) + '</td>'
        + '<td>' + s.elapsed_sec + '</td>'
        + '<td>' + escapeHtml(info.step) + '</td>'
        + '<td>' + escapeHtml(info.method) + '</td>'
        + '<td>' + escapeHtml(info.url) + '</td>'
        + '<td>' + escapeHtml(s.status_code || '-') + '</td>'
        + '<td>' + s.latency + '</td>'
        + '<td>' + resultText + '</td>';
      tr.onclick = function(e) {{
        var idx = parseInt(this.dataset.idx);
        if (state.expandedRow === this) {{
          var next = this.nextSibling;
          if (next && next.className === 'detail-row') next.remove();
          state.expandedRow = null;
          return;
        }}
        if (state.expandedRow) {{
          var oldNext = state.expandedRow.nextSibling;
          if (oldNext && oldNext.className === 'detail-row') oldNext.remove();
        }}
        var detailTr = document.createElement('tr');
        detailTr.className = 'detail-row';
        detailTr.innerHTML = renderDetailRow(state.items[idx]);
        this.parentNode.insertBefore(detailTr, this.nextSibling);
        state.expandedRow = this;
      }};
      tbody.appendChild(tr);
    }});
    renderPager();
  }}

  function renderPager() {{
    var totalPages = Math.max(1, Math.ceil(state.total / pageSize));
    if (state.page > totalPages) state.page = totalPages;
    var info = document.createElement('span');
    info.style.cssText = 'padding:4px 12px;font-size:13px;color:#6b7280;line-height:28px;';
    info.textContent = '共 ' + state.total + ' 条 / ' + totalPages + ' 页';
    pagerEl.appendChild(info);
    function btn(text, page, active) {{
      var b = document.createElement('button');
      b.textContent = text;
      b.disabled = (page < 1 || page > totalPages);
      if (active) b.className = 'active';
      b.onclick = function() {{ state.page = page; state.expandedRow = null; loadPage(); }};
      pagerEl.appendChild(b);
    }}
    btn('首页', 1, state.page === 1);
    btn('上一页', state.page - 1, false);
    var win = [];
    for (var p = Math.max(1, state.page - 4); p <= Math.min(totalPages, state.page + 4); p++) win.push(p);
    win.forEach(function(p) {{ btn(String(p), p, p === state.page); }});
    btn('下一页', state.page + 1, false);
    btn('末页', totalPages, state.page === totalPages);
  }}

  document.getElementById('filter-result').onchange = function() {{ state.page = 1; loadPage(); }};
  document.getElementById('filter-status').oninput = function() {{ state.page = 1; loadPage(); }};
  document.getElementById('filter-step').oninput = function() {{ state.page = 1; loadPage(); }};
  document.getElementById('filter-latency').oninput = function() {{ state.page = 1; loadPage(); }};

  // 每页条数切换：同步当前 pageSize，回到第 1 页重新加载
  var pageSizeSel = document.getElementById('page-size-select');
  if (pageSizeSel) {{
    var pageOpts = Array.prototype.slice.call(pageSizeSel.options);
    var pageFound = pageOpts.some(function(o) {{ return o.value === String(pageSize); }});
    if (!pageFound) {{
      var opt = document.createElement('option');
      opt.value = String(pageSize);
      opt.textContent = pageSize + ' 条';
      pageSizeSel.appendChild(opt);
    }}
    pageSizeSel.value = String(pageSize);
    pageSizeSel.onchange = function() {{
      pageSize = parseInt(this.value, 10) || 10;
      state.page = 1;
      loadPage();
    }};
  }}

  var sortHeaders = tableEl.querySelectorAll('th[data-sort]');
  sortHeaders.forEach(function(th) {{
    th.onclick = function() {{
      var key = this.dataset.sort;
      if (key === 'index') key = 'seq';
      if (state.sortKey === key) {{
        state.sortDir = -state.sortDir;
      }} else {{
        state.sortKey = key;
        state.sortDir = 1;
      }}
      sortHeaders.forEach(function(h) {{
        var ind = h.querySelector('.sort-ind');
        if (ind) ind.remove();
      }});
      var ind = document.createElement('span');
      ind.className = 'sort-ind';
      ind.textContent = state.sortDir > 0 ? '↑' : '↓';
      this.appendChild(ind);
      state.page = 1;
      loadPage();
    }};
  }});

  if (inlineSamples && Array.isArray(inlineSamples)) {{
    inlineTagEl.style.display = 'block';
    inlineTagEl.textContent = '完整版报告：已内联 ' + inlineSamples.length + ' 条请求详情，可离线查看';
  }}

  loadPage();
}})();
</script>
</body>
</html>"""
    return html


# 兼容旧测试和外部调用方，避免报告渲染函数改名造成导入失败。
def _render_html_report(data: dict[str, Any]) -> str:
    if isinstance(data, LoadTestResult):
        data = data.to_dict()
    inline_samples = data.get("samples") if isinstance(data, dict) else None
    return render_load_test_report_html(data, inline_samples=inline_samples)
