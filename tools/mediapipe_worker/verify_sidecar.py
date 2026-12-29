"""MediaPipe Sidecar 真实验收（可重复执行）：安装探活 + IPC + 崩溃恢复 + 超时 + 回退 + 关闭。

全部走真实子进程与真实模型，不做 Mock。前置：已按
``python tools/mediapipe_worker/build.py`` 生成 ``<root>/MediaPipeWorker``，并已下载
``face_landmarker.task``（可由 ``tools.model_management.probe_tool_assets --download``
或主程序首启补齐完成）。

    python tools/mediapipe_worker/verify_sidecar.py

退出码 0 = 全部 PASS；1 = 有 FAIL。会临时改名 ``MediaPipeWorker`` 目录以验证回退，
结束后恢复（异常中断时请手工确认目录名）。
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from app.core import landmarker, mediapipe_sidecar  # noqa: E402
from app.core.tools import tool_installer  # noqa: E402
from app.core.tools.tool_manifest import get  # noqa: E402
from app.core.tools.tool_registry import registry  # noqa: E402

FACE = ROOT / "assets" / "testset" / "frontal.jpg"
rows: list[tuple[str, str, str]] = []


def show(step: str, ok: bool, detail: str) -> None:
    rows.append((step, "PASS" if ok else "FAIL", detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {step} :: {detail}")


def main() -> int:
    spec = get("mediapipe")
    print("组件目录:", mediapipe_sidecar.worker_dir())
    print("启动命令:", mediapipe_sidecar.worker_launch(mediapipe_sidecar.model_file()))

    # 1) 安装：校验哈希 → 探活（sidecar 真起进程 + 真实人脸）
    tool_installer.reset_state(spec)
    ok, detail = tool_installer.install(spec)
    show("install+probe", ok, detail)
    print("registry state:", registry().state("mediapipe"))

    # 2) Sidecar selftest（独立调用）
    ok, detail = mediapipe_sidecar.selftest()
    show("sidecar.selftest", ok, detail)

    # 3) 主程序接口：landmarker.status / analyze 真实 478 点
    landmarker.reset()
    st = landmarker.status()
    show("landmarker.status", st.get("backend") == "mediapipe-sidecar",
         f"{st.get('backend')} · {st.get('landmark_count')} 点 · {st.get('reason')}")

    frame = cv2.imread(str(FACE))
    got = landmarker.analyze(frame)
    ok = (got.get("backend") == "mediapipe-sidecar"
          and got.get("landmark_count") == 478
          and got.get("landmarks_3d") is True
          and bool(got.get("pose", {}).get("valid")))
    show("landmarker.analyze(478)", ok,
         f"backend={got.get('backend')} 点数={got.get('landmark_count')} "
         f"pose={got.get('pose')} blendshape_source={got.get('blendshape_source')}")

    # 4) 崩溃恢复：直接杀掉 Worker 进程，再调用应自动重启
    w = mediapipe_sidecar.worker()
    w.start()
    pid = w._proc.pid
    w._proc.kill()
    time.sleep(0.8)
    got = landmarker.analyze(frame)
    show("crash+restart", got.get("backend") == "mediapipe-sidecar"
         and w.alive, f"旧 pid={pid} 被杀；重启后 alive={w.alive} 点数={got.get('landmark_count')}")

    # 5) 超时判定：把读超时压到 0.02s，用大图 detect 强制超时
    real_request = w._request

    def shrink(payload, timeout=10.0):
        return real_request(payload, timeout=0.02)

    w._request = shrink  # type: ignore[assignment]
    try:
        big = cv2.resize(frame, (3840, 3840))
        w.start() if not w.alive else None
        w.detect(big, int(time.time() * 1000))
        show("timeout", False, "未触发超时")
    except mediapipe_sidecar.SidecarError as exc:
        show("timeout", "超时" in str(exc), str(exc))
    finally:
        w._request = real_request  # type: ignore[assignment]
        w.stop()

    # 6) 启动失败（组件目录消失）：主链路必须回退五点几何，不崩
    mediapipe_sidecar.shutdown()
    worker_root = ROOT / "MediaPipeWorker"
    moved = ROOT / "MediaPipeWorker.off"
    os.rename(worker_root, moved)
    try:
        landmarker.reset()
        got = landmarker.analyze(frame)
        show("worker_missing_fallback", got.get("backend") == "geometry"
             and bool(got.get("notes")),
             f"backend={got.get('backend')} notes={got.get('notes')}")
        five = np.array([[180, 220], [290, 220], [235, 300], [200, 380], [270, 380]],
                        dtype=np.float32)
        got2 = landmarker.analyze(frame, [120, 150, 220, 300], five)
        show("fallback_chain_ok", isinstance(got2, dict)
             and got2.get("backend") == "geometry"
             and got2.get("landmark_count") == 5
             and bool(got2.get("pose", {}).get("valid")),
             f"backend={got2.get('backend')} 点数={got2.get('landmark_count')} "
             f"pose={got2.get('pose', {}).get('label')}")
    finally:
        os.rename(moved, worker_root)
        landmarker.reset()

    # 7) 正常关闭
    ok, detail = mediapipe_sidecar.selftest()
    mediapipe_sidecar.shutdown()
    show("graceful_shutdown", ok and mediapipe_sidecar.worker().alive is False, detail)

    print("\n=== 汇总 ===")
    for step, res, detail in rows:
        print(f"{res}\t{step}\t{detail}")
    return 0 if all(r[1] == "PASS" for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
