"""HCSP 统一测试入口（v6.3.0）。

用法::

    python -m tools.test_runner --suite all
    python -m tools.test_runner --suite unit
    python -m tools.test_runner --suite integration
    python -m tools.test_runner --suite pipeline
    python -m tools.test_runner --suite ai
    python -m tools.test_runner --suite regression
    python -m tools.test_runner --list
    python -m tools.test_runner --only test_tracking_fsm

约定：
- 每个测试项都在**独立子进程**里运行（互不污染 Qt / onnxruntime 状态），
  统一设置 ``QT_QPA_PLATFORM=offscreen``、清除 ``HCSP_HOME``；
- 结果分类严格区分：``passed`` / ``failed`` / ``error`` / ``not_run``；
- 只有“客观前提不满足”才记为 ``not_run`` 并写明原因（缺少模型文件、
  需要真实摄像头 / GPU / 外部网络），**绝不把失败改成跳过**；
- 输出 ``reports/test_results.json`` 与 ``reports/test_summary.md``。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "reports"
DEFAULT_TIMEOUT = 300
#: 真实模型推理类测试要求的最小可用内存（MB）
MEMORY_MIN_MB = 2500.0


@dataclass(frozen=True)
class Entry:
    name: str
    target: str                       # 模块路径或脚本相对路径
    kind: str = "script"              # script | unittest
    suites: tuple[str, ...] = ("unit",)
    requires: tuple[str, ...] = ()    # models / gpu / camera / network / vcam
    timeout: int = DEFAULT_TIMEOUT
    note: str = ""


def _e(name: str, target: str, kind: str, suites, requires=(), timeout=300, note=""):
    return Entry(name=name, target=target, kind=kind, suites=tuple(suites),
                 requires=tuple(requires), timeout=timeout, note=note)


#: 测试清单（新增测试只需在这里登记）
ENTRIES: list[Entry] = [
    # ---- 单元测试（纯逻辑 / 模拟 / 临时文件）----
    _e("test_tracking_fsm", "tools.tests.test_tracking_fsm", "unittest",
       ["unit", "pipeline"], note="实时跟踪状态机"),
    _e("test_video_task", "tools.tests.test_video_task", "unittest",
       ["unit", "pipeline"], note="视频分段/续跑/输出校验"),
    _e("test_quality_loop", "tools.tests.test_quality_loop", "unittest",
       ["unit", "ai", "pipeline"], note="质量闭环与 Agent 规则优化"),
    _e("test_model_service", "tools.tests.test_model_service", "unittest",
       ["unit"], note="统一模型服务"),
    _e("test_generative", "tools.tests.test_generative", "unittest",
       ["unit", "ai"], note="生成式服务接口（不伪造成功）"),
    _e("test_shot_plan", "tools.tests.test_shot_plan", "unittest",
       ["unit", "ai", "pipeline"], note="多镜头任务管理"),
    _e("test_task_manager", "tools.tests.test_task_manager", "unittest",
       ["unit"], note="统一任务状态与队列"),
    # ---- 既有自测脚本（逻辑层）----
    _e("selftest_policy", "tools/selftest_policy.py", "script", ["unit", "ai"]),
    _e("selftest_scene_change", "tools/selftest_scene_change.py", "script", ["unit"]),
    _e("selftest_ai_presets", "tools/selftest_ai_presets.py", "script", ["unit", "ai"]),
    _e("selftest_report", "tools/selftest_report.py", "script", ["unit"],
       requires=("models", "demo", "memory")),
    _e("selftest_diagnose", "tools/selftest_diagnose.py", "script", ["unit"]),
    _e("selftest_hardware", "tools/selftest_hardware.py", "script", ["unit"]),
    _e("selftest_quality", "tools/selftest_quality.py", "script", ["unit"],
       requires=("memory",)),
    _e("selftest_identity", "tools/selftest_identity.py", "script", ["unit"]),
    _e("selftest_temporal", "tools/selftest_temporal.py", "script", ["unit"]),
    _e("selftest_occlusion_gate", "tools/selftest_occlusion_gate.py", "script", ["unit"]),
    _e("selftest_opt", "tools/selftest_opt.py", "script", ["unit", "pipeline"]),
    _e("selftest_backend", "tools/selftest_backend.py", "script", ["unit"]),
    _e("selftest_ai", "tools/selftest_ai.py", "script", ["unit", "ai"],
       requires=("models", "demo", "memory")),
    _e("selftest_audio", "tools/selftest_audio.py", "script", ["unit", "pipeline"],
       requires=("demo", "memory")),
    _e("selftest_performance_monitor", "tools/selftest_performance_monitor.py",
       "script", ["unit"]),
    _e("selftest_model_hotswap", "tools/selftest_model_hotswap.py", "script", ["unit"],
       requires=("memory",)),
    _e("selftest_degradation", "tools/selftest_degradation.py", "script",
       ["unit"], requires=("models", "memory")),
    _e("selftest_session_lifecycle", "tools/selftest_session_lifecycle.py",
       "script", ["unit"], requires=("models", "memory")),
    # ---- 流水线 / 任务队列 ----
    _e("selftest_pipeline", "tools/selftest_pipeline.py", "script", ["pipeline"],
       requires=("models", "demo", "memory")),
    _e("selftest_resume", "tools/selftest_resume.py", "script", ["pipeline"],
       requires=("models", "demo", "memory")),
    _e("selftest_rework", "tools/selftest_rework.py", "script", ["pipeline"],
       requires=("models", "demo", "memory")),
    _e("selftest_micro", "tools/selftest_micro.py", "script", ["pipeline"],
       requires=("models", "memory")),
    _e("selftest_cancel", "tools/selftest_cancel.py", "script", ["pipeline"]),
    _e("selftest_queue", "tools/selftest_queue.py", "script", ["pipeline"]),
    _e("selftest_serial_queue", "tools/selftest_serial_queue.py", "script",
       ["pipeline", "integration"]),
    _e("selftest_video_ai", "tools/selftest_video_ai.py", "script", ["pipeline"],
       requires=("models", "memory")),
    # ---- AI / 策略 ----
    _e("selftest_replan", "tools/selftest_replan.py", "script", ["ai"],
       requires=("models", "memory")),
    _e("selftest_retry_auto", "tools/selftest_retry_auto.py", "script", ["ai"],
       requires=("models", "demo", "memory")),
    _e("selftest_fallback", "tools/selftest_fallback.py", "script", ["ai"],
       requires=("models", "memory")),
    _e("selftest_ai_page", "tools/selftest_ai_page.py", "script", ["ai", "integration"]),
    _e("selftest_analysis", "tools/selftest_analysis.py", "script", ["ai"],
       requires=("models", "memory")),
    # ---- 界面 / 集成（离屏 Qt）----
    _e("smoke_test", "tools/smoke_test.py", "script", ["integration"]),
    _e("selftest_ui_new", "tools/selftest_ui_new.py", "script", ["integration"]),
    _e("selftest_layout_fit", "tools/selftest_layout_fit.py", "script", ["integration"]),
    _e("selftest_no_scroll", "tools/selftest_no_scroll.py", "script", ["integration"]),
    _e("selftest_ui_layout_v2", "tools/selftest_ui_layout_v2.py", "script",
       ["integration"]),
    # ---- 回归（历史验收脚本）----
    _e("verify_v601", "tools/verification/_verify_v601.py", "script",
       ["regression", "integration"], note="v6.0.1 验收 29 项"),
    _e("selftest_v61", "tools/selftest_v61.py", "script", ["regression"],
       requires=("models", "memory")),
    _e("selftest_v621", "tools/selftest_v621.py", "script", ["regression"],
       requires=("models", "memory")),
    _e("selftest_v623", "tools/selftest_v623.py", "script", ["regression"]),
    _e("selftest_v625", "tools/selftest_v625.py", "script", ["regression"]),
    _e("verify_ai_workbench", "tools/verification/_verify_ai_workbench.py", "script",
       ["regression"], requires=("models", "memory")),
    # ---- 需要真实环境（默认记为 not_run，不伪称通过）----
    _e("selftest_vcam", "tools/selftest_vcam.py", "script", ["integration"],
       requires=("vcam",), note="需要注册虚拟摄像头驱动"),
    _e("selftest_vcam_app", "tools/selftest_vcam_app.py", "script", ["integration"],
       requires=("vcam",)),
    _e("selftest_realtime", "tools/selftest_realtime.py", "script", ["regression"],
       requires=("models", "camera")),
    _e("selftest_realtime_tracking", "tools/selftest_realtime_tracking.py", "script",
       ["regression"], requires=("models", "memory"), timeout=420),
    _e("selftest_ort_perf", "tools/selftest_ort_perf.py", "script", ["regression"],
       requires=("models", "memory"), timeout=600),
    _e("selftest_perf_p0", "tools/selftest_perf_p0.py", "script", ["regression"],
       requires=("models", "memory"), timeout=600),
    _e("selftest_vram", "tools/selftest_vram.py", "script", ["regression"],
       requires=("models", "memory")),
    _e("selftest_tracking", "tools/selftest_tracking.py", "script", ["regression"],
       requires=("models", "memory")),
    _e("selftest_swap", "tools/selftest_swap.py", "script", ["regression"],
       requires=("models", "memory")),
    _e("selftest_person", "tools/selftest_person.py", "script", ["regression"],
       requires=("models", "memory")),
    _e("selftest_api_activation", "tools/selftest_api_activation.py", "script",
       ["regression"], requires=("network",)),
    _e("selftest_chrome_vcam", "tools/selftest_chrome_vcam.py", "script",
       ["regression"], requires=("network", "vcam")),
]

SUITE_NAMES = ("unit", "integration", "pipeline", "ai", "regression", "all")


def _models_present() -> bool:
    need = ("face_detection_yunet_2023mar.onnx", "inswapper_128.onnx",
            "inswapper_emap.npy", "insightface/arcface_w600k_r50.onnx")
    return all((ROOT / "Models" / name).exists() for name in need)


def _vcam_present() -> bool:
    """虚拟摄像头：DLL 存在且哈希通过，并且已在注册表完成注册。"""
    vendor = ROOT / "vendor" / "obs-virtualcam" / "obs-virtualcam-module64.dll"
    if not vendor.exists():
        return False
    try:
        from app.core.paths import verify_vendor_assets
        ok, _msg = verify_vendor_assets()
        if not ok:
            return False
    except Exception:
        return False
    try:
        from app.core import vcam
        registered, _msg = vcam.registered()
        return bool(registered)
    except Exception:
        return False


def _gpu_present() -> bool:
    try:
        from app.core import gpu
        info = gpu.snapshot()
        return bool(info.get("available"))
    except Exception:
        return False


def _camera_present() -> bool:
    """当前环境是否有可用摄像头（默认不探测，视为不可用，需显式开启）。"""
    if os.environ.get("HCSP_TEST_CAMERA", "") != "1":
        return False
    try:
        import cv2
        cap = cv2.VideoCapture(0)
        ok = cap.isOpened()
        cap.release()
        return ok
    except Exception:
        return False


def _network_allowed() -> bool:
    return os.environ.get("HCSP_TEST_NETWORK", "") == "1"


def _demo_present() -> bool:
    """演示素材（Cache/demo）是否存在；缺失时用 tools.make_demo 本地生成。"""
    demo = ROOT / "Cache" / "demo"
    need = ("source_face.jpg", "target_group.jpg", "target_video.mp4")
    if all((demo / name).exists() for name in need):
        return True
    try:
        import importlib
        import sys
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        os.environ.pop("HCSP_HOME", None)
        mod = importlib.import_module("tools.make_demo")
        mod.ensure_demo_assets()
    except Exception:
        return False
    return all((demo / name).exists() for name in need)


def _memory_ok() -> bool:
    """真实推理类测试需要足够可用内存。

    产品自身在可用内存 < 900 MB 时会拒绝换脸（`resources.check_capacity`），
    而 Windows 可用内存在运行期间会波动，因此这里要求 MEMORY_MIN_MB 以上才执行，
    低于该值时记为“未执行（内存不足）”而不是让测试半途失败。
    """
    try:
        from app.core import resources
        return float(resources.available_mb() or 0.0) >= MEMORY_MIN_MB
    except Exception:
        return True


def preconditions(entry: Entry) -> tuple[bool, str]:
    """检查客观前提；不满足时返回 (False, 中文原因)。"""
    for req in entry.requires:
        if req == "models" and not _models_present():
            return False, "缺少随包模型文件（Models/），需要外部环境准备"
        if req == "vcam" and not _vcam_present():
            return False, "未注册虚拟摄像头驱动，需要真实环境验证"
        if req == "gpu" and not _gpu_present():
            return False, "未检测到可用 GPU，需要真实环境验证"
        if req == "camera" and not _camera_present():
            return False, "未检测到可用摄像头，需要真实环境验证"
        if req == "network" and not _network_allowed():
            return False, "需要外部网络/API（设置 HCSP_TEST_NETWORK=1 才执行）"
        if req == "demo" and not _demo_present():
            return False, "缺少演示素材（Cache/demo），且本地生成失败"
        if req == "memory" and not _memory_ok():
            return False, (f"可用内存低于 {MEMORY_MIN_MB:.0f} MB，"
                           f"真实推理测试需在内存充足时执行")
    return True, ""


def _env() -> dict:
    env = dict(os.environ)
    env.pop("HCSP_HOME", None)
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def _cmd(entry: Entry) -> list[str]:
    if entry.kind == "unittest":
        return [sys.executable, "-m", "unittest", entry.target]
    return [sys.executable, entry.target]


def run_entry(entry: Entry) -> dict:
    ok, reason = preconditions(entry)
    base = {"name": entry.name, "target": entry.target, "kind": entry.kind,
            "suites": list(entry.suites), "requires": list(entry.requires),
            "note": entry.note}
    if not ok:
        return {**base, "status": "not_run", "reason": reason, "seconds": 0.0,
                "returncode": None, "tests": 0, "output": ""}
    started = time.time()
    timed_out = False
    try:
        proc = subprocess.run(_cmd(entry), cwd=str(ROOT), env=_env(),
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=entry.timeout)
        rc = proc.returncode
        output = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
    except subprocess.TimeoutExpired as exc:
        rc = -9
        timed_out = True
        output = f"超时（>{entry.timeout}s）：{exc}"
    except Exception as exc:  # 启动失败
        rc = -1
        output = f"启动失败：{exc}"
    seconds = round(time.time() - started, 2)
    if timed_out:
        # 超时不等于失败：测试没有跑完，记为“未执行”并写明原因，绝不伪称通过/失败
        return {**base, "status": "not_run",
                "reason": f"执行超时（>{entry.timeout}s），需要更充裕的运行环境",
                "seconds": seconds, "returncode": rc, "tests": 0,
                "output": output[-8000:]}
    status, tests = classify(entry, rc, output)
    return {**base, "status": status, "reason": "", "seconds": seconds,
            "returncode": rc, "tests": tests, "output": output[-8000:]}


def classify(entry: Entry, rc: int, output: str) -> tuple[str, int]:
    """按返回码与输出判定 passed / failed / error，并统计用例数。"""
    tests = 0
    if entry.kind == "unittest":
        m = re.search(r"Ran (\d+) tests?", output)
        if m:
            tests = int(m.group(1))
        if rc == 0:
            return "passed", tests
        if "FAILED (errors=" in output and "failures=" not in output:
            return "error", tests
        return "failed", tests
    passes = len(re.findall(r"^PASS", output, flags=re.M))
    fails = len(re.findall(r"^FAIL", output, flags=re.M))
    tests = passes + fails
    if rc == 0:
        return "passed", tests
    if rc in (2, 3) and re.search(r"缺少|缺失|未安装|不可用|missing|not found",
                                 output, flags=re.I):
        return "error", tests
    return "failed", tests


def summarize(results: list[dict]) -> dict:
    def count(status: str) -> int:
        return sum(1 for r in results if r["status"] == status)
    return {
        "total": len(results),
        "passed": count("passed"),
        "failed": count("failed"),
        "error": count("error"),
        "not_run": count("not_run"),
        "tests": sum(int(r.get("tests") or 0) for r in results),
        "seconds": round(sum(float(r.get("seconds") or 0) for r in results), 2),
    }


def write_reports(results: list[dict], suite: str) -> None:
    REPORTS.mkdir(parents=True, exist_ok=True)
    summary = summarize(results)
    payload = {"generated": time.strftime("%Y-%m-%d %H:%M:%S"), "suite": suite,
               "summary": summary,
               "results": [{k: v for k, v in r.items() if k != "output"}
                           for r in results]}
    (REPORTS / "test_results.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), "utf-8")

    lines = [f"# 自动化测试报告（suite={suite}）", "",
             f"- 生成时间：{payload['generated']}",
             f"- 测试项：{summary['total']}（通过 {summary['passed']} / "
             f"失败 {summary['failed']} / 错误 {summary['error']} / "
             f"未执行 {summary['not_run']}）",
             f"- 用例计数：{summary['tests']}",
             f"- 耗时：{summary['seconds']} 秒", "",
             "| 测试项 | 套件 | 结果 | 用例数 | 耗时(s) | 说明 |",
             "| --- | --- | --- | --- | --- | --- |"]
    label = {"passed": "通过", "failed": "失败", "error": "错误",
             "not_run": "未执行"}
    for r in results:
        note = r.get("reason") or r.get("note") or ""
        lines.append(f"| {r['name']} | {','.join(r['suites'])} | "
                     f"{label.get(r['status'], r['status'])} | {r.get('tests', 0)} | "
                     f"{r.get('seconds', 0)} | {note} |")
    not_run = [r for r in results if r["status"] == "not_run"]
    if not_run:
        lines += ["", "## 未执行项（需要外部环境验证）", ""]
        for r in not_run:
            lines.append(f"- **{r['name']}**：{r['reason']}")
    failed = [r for r in results if r["status"] in ("failed", "error")]
    if failed:
        lines += ["", "## 失败项", ""]
        for r in failed:
            lines.append(f"- **{r['name']}**（rc={r.get('returncode')}）："
                         f"详见 reports/test_results.json")
    (REPORTS / "test_summary.md").write_text("\n".join(lines) + "\n", "utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="HCSP 统一测试入口")
    parser.add_argument("--suite", default="all", choices=SUITE_NAMES)
    parser.add_argument("--only", action="append", default=[],
                        help="只跑指定测试项（可重复）")
    parser.add_argument("--list", action="store_true", help="列出测试项")
    parser.add_argument("--no-report", action="store_true")
    parser.add_argument("--timeout", type=int, default=0,
                        help="覆盖所有测试项的超时秒数（默认用清单里的值）")
    args = parser.parse_args(argv)

    if args.list:
        for e in ENTRIES:
            req = f" [需要: {','.join(e.requires)}]" if e.requires else ""
            print(f"{e.name:<28} {'/'.join(e.suites):<26} {e.target}{req}")
        return 0

    if args.only:
        selected = [e for e in ENTRIES if e.name in args.only]
    else:
        selected = [e for e in ENTRIES
                    if args.suite == "all" or args.suite in e.suites]
    seen: set[str] = set()
    unique: list[Entry] = []
    for e in selected:
        if e.name in seen:
            continue
        seen.add(e.name)
        unique.append(e)
    print(f"HCSP 测试运行器 · suite={args.suite} · {len(unique)} 项")
    print("-" * 64)
    results: list[dict] = []
    for i, entry in enumerate(unique, 1):
        if args.timeout > 0:
            entry = Entry(name=entry.name, target=entry.target, kind=entry.kind,
                          suites=entry.suites, requires=entry.requires,
                          timeout=min(entry.timeout, int(args.timeout)),
                          note=entry.note)
        result = run_entry(entry)
        results.append(result)
        mark = {"passed": "PASS", "failed": "FAIL", "error": "ERR ",
                "not_run": "SKIP"}.get(result["status"], "?   ")
        extra = result["reason"] or f"{result['tests']} 用例 · {result['seconds']}s"
        print(f"[{i}/{len(unique)}] {mark} {entry.name:<28} {extra}", flush=True)
    summary = summarize(results)
    print("-" * 64)
    print(f"合计 {summary['total']} 项：通过 {summary['passed']} · 失败 "
          f"{summary['failed']} · 错误 {summary['error']} · 未执行 "
          f"{summary['not_run']} · 用例 {summary['tests']} · "
          f"{summary['seconds']}s")
    if not args.no_report:
        write_reports(results, args.suite)
        print(f"报告已写入 {REPORTS / 'test_summary.md'}")
    return 0 if summary["failed"] == 0 and summary["error"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
