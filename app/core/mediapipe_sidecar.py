"""MediaPipe Worker 客户端：主程序与独立 Sidecar 子进程之间的 IPC。

为什么要 Sidecar：MediaPipe 对 NumPy/Protobuf 版本有硬约束，直接装进主程序
venv 会与现有 OpenCV 4.14 / NumPy 2.5.5 / onnxruntime 1.32 冲突。Sidecar 自带
独立 venv（MediaPipeWorker\\python.exe 或 .venv\\Scripts\\python.exe），
主程序只通过 stdin/stdout 传 JPEG 帧与 JSON，不共享任何原生库。

协议（逐行 UTF-8 JSON）：
  请求 {"cmd":"detect","ts":<int ms>,"img":"<base64 jpg>"}
  应答 {"ok":true,"faces":[{"landmarks":[[x,y,z],...478],"blendshapes":{"browInnerUp":0.3,...},
                        "matrix":[16 floats],"image_size":[w,h]}],"ms":12}
  其他命令：{"cmd":"ping"} → {"ok":true,"version":...}；{"cmd":"quit"}
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import threading
import time
from pathlib import Path

import cv2
import numpy as np

from .error_log import note_swallowed
from .paths import APP_ROOT, BUNDLE_ROOT, TOOL_RUNTIME_DIR
from .tools import tool_paths
from .tools.tool_manifest import get as get_spec
from .tools.tool_registry import registry

WORKER_NAME = "MediaPipeWorker"
_START_TIMEOUT = 20.0
_JPEG_QUALITY = 92


def worker_dir() -> Path | None:
    env = os.environ.get("HCSP_MEDIAPIPE_WORKER", "").strip()
    if env:
        cand = Path(env)
        if cand.is_dir():
            return cand
    for root in (BUNDLE_ROOT, APP_ROOT):
        cand = root / WORKER_NAME
        if cand.is_dir():
            return cand
    return None


def worker_python() -> Path | None:
    """兼容旧调用：返回 Worker 目录内的 Python 解释器（打包版没有，只有 worker.exe）。"""
    d = worker_dir()
    if d is None:
        return None
    for rel in ("python.exe", ".venv/Scripts/python.exe", "venv/Scripts/python.exe"):
        p = d / rel
        if p.is_file():
            return p
    return None


def worker_launch(model: Path) -> list[str] | None:
    """Worker 启动命令：优先打包好的 worker.exe（不依赖目标机 Python），其次目录内 venv/解释器。"""
    d = worker_dir()
    if d is None:
        return None
    exe = d / ("MediaPipeWorker.exe" if os.name == "nt" else "MediaPipeWorker")
    if not exe.is_file():
        exe = d / ("worker.exe" if os.name == "nt" else "worker")
    if exe.is_file():
        return [str(exe), "--model", str(model)]
    py = worker_python()
    if py is None:
        return None
    return [str(py), "-u", str(d / "worker.py"), "--model", str(model)]


def model_file() -> Path | None:
    spec = get_spec("mediapipe")
    if spec is None:
        return None
    for item in spec.files:
        p = tool_paths.runtime_target(spec, item)
        if p.is_file():
            return p
    return None


def _prereqs_ok() -> bool:
    """物理条件就绪（目录 + 可执行 + 模型），不看注册表状态——供安装期探活使用。"""
    d = worker_dir()
    model = model_file()
    return d is not None and model is not None and worker_launch(model) is not None


def available() -> bool:
    """运行期可用：注册表 READY/DEGRADED 且物理条件齐备。"""
    return registry().usable("mediapipe") and _prereqs_ok()


class SidecarError(RuntimeError):
    pass


class _Worker:
    def __init__(self) -> None:
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._seq = 0

    # ---- 生命周期 ----
    def start(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            return
        d = worker_dir()
        model = model_file()
        cmd = worker_launch(model) if model is not None else None
        if cmd is None or d is None or model is None:
            raise SidecarError("MediaPipe Worker 缺失（worker.exe/解释器、目录、.task 模型缺一）")
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"
        env["MEDIAPIPE_WORKER_MODEL"] = str(model)
        env["MEDIAPIPE_WORKER_HOME"] = str(d)
        creation = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
        self._proc = subprocess.Popen(
            cmd, cwd=str(d), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding="utf-8", env=env,
            creationflags=creation)
        reply = self._request({"cmd": "ping"}, timeout=_START_TIMEOUT)
        if not reply.get("ok"):
            self.stop()
            raise SidecarError(f"Worker 启动失败：{reply}")

    def stop(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.stdin.write(json.dumps({"cmd": "quit"}) + "\n")
                proc.stdin.flush()
                proc.wait(timeout=3)
        except Exception as exc:
            note_swallowed("app/core/mediapipe_sidecar.py:stop", exc)
        finally:
            try:
                if proc.poll() is None:
                    proc.kill()
            except Exception as exc:
                note_swallowed("app/core/mediapipe_sidecar.py:kill", exc)

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    # ---- 通信 ----
    def _readline(self, timeout: float) -> str:
        """带超时的读一行：Worker 卡死时必须能被判定超时，而不是永久阻塞主线程。"""
        box: dict[str, object] = {}

        def _read() -> None:
            try:
                box["line"] = self._proc.stdout.readline()
            except Exception as exc:  # noqa: BLE001 - 线程内异常转存给调用方
                box["err"] = exc

        t = threading.Thread(target=_read, name="mediapipe-read", daemon=True)
        t.start()
        t.join(timeout)
        if t.is_alive():
            self._kill()
            raise SidecarError(f"Worker 响应超时（>{timeout:.2f}s），已终止进程")
        if "err" in box:
            raise SidecarError(f"Worker 读取失败：{box['err']}")
        return str(box.get("line") or "")

    def _kill(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=3)
        except Exception as exc:
            note_swallowed("app/core/mediapipe_sidecar.py:_kill", exc)
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            try:
                if stream is not None:
                    stream.close()
            except Exception as exc:
                note_swallowed("app/core/mediapipe_sidecar.py:_kill/close", exc)

    def _request(self, payload: dict, timeout: float = 10.0) -> dict:
        if self._proc is None or self._proc.poll() is not None:
            raise SidecarError("Worker 未运行")
        with self._lock:
            self._seq += 1
            payload = {**payload, "seq": self._seq}
            try:
                self._proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
                self._proc.stdin.flush()
            except Exception as exc:
                self._kill()
                raise SidecarError(f"Worker 写入失败（进程可能已崩溃）：{exc}") from exc
            line = self._readline(timeout)
        if not line:
            err = ""
            try:
                err = self._proc.stderr.read(2000) if (self._proc and self._proc.stderr) else ""
            except Exception as exc:
                note_swallowed("app/core/mediapipe_sidecar.py:stderr", exc)
            self._kill()
            raise SidecarError(f"Worker 无响应（已退出？）{err[-400:]}")
        try:
            return json.loads(line)
        except json.JSONDecodeError as exc:
            raise SidecarError(f"Worker 返回非 JSON：{line[:200]}") from exc

    def detect(self, frame_bgr: np.ndarray, timestamp_ms: int | None = None) -> dict:
        if not self.alive:
            self.start()
        ok, buf = cv2.imencode(".jpg", frame_bgr,
                               [int(cv2.IMWRITE_JPEG_QUALITY), _JPEG_QUALITY])
        if not ok:
            raise SidecarError("JPEG 编码失败")
        ts = int(timestamp_ms if timestamp_ms is not None else time.time() * 1000)
        reply = self._request({"cmd": "detect", "ts": ts,
                               "img": base64.b64encode(buf.tobytes()).decode("ascii")})
        if not reply.get("ok"):
            raise SidecarError(str(reply.get("error") or reply))
        return reply

    def health(self) -> dict:
        if not self.alive:
            self.start()
        return self._request({"cmd": "health"})


_WORKER: _Worker | None = None
_LOCK = threading.Lock()


def worker() -> _Worker:
    global _WORKER
    with _LOCK:
        if _WORKER is None:
            _WORKER = _Worker()
        return _WORKER


def shutdown() -> None:
    global _WORKER
    with _LOCK:
        if _WORKER is not None:
            _WORKER.stop()
            _WORKER = None


def detect(frame_bgr: np.ndarray, timestamp_ms: int | None = None) -> dict:
    return worker().detect(frame_bgr, timestamp_ms)


def selftest(task: object = None) -> tuple[bool, str]:
    """探活：起 Worker → 真实人脸样本 → 检测 → 校验点位数与表情系数。

    合成色块 MediaPipe 检不出人脸，所以探活用随 Worker 分发的 probe_face.jpg；
    该样本缺失时才退回合成图（此时失败应判定为探活输入不可靠，而非模型坏了）。
    """
    try:
        if not _prereqs_ok():
            return False, "MediaPipe Sidecar 未就绪（worker.exe/解释器、组件目录、.task 模型缺一）"
        w = worker()
        w.start()
        health = w.health()
        h = _probe_frame()
        reply = w.detect(h, 1000)
        faces = reply.get("faces") or []
        if not faces:
            return False, "探活图未检出人脸（模型可能未加载）"
        n = len(faces[0].get("landmarks") or [])
        if n < 400:
            return False, f"点位数量异常：{n}"
        blend = len(faces[0].get("blendshapes") or {})
        return True, (f"Worker v{health.get('version', '?')} 点位 {n} · "
                     f"blendshape {blend} · {reply.get('ms', '?')}ms")
    except SidecarError as exc:
        return False, str(exc)
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"


def _probe_frame() -> np.ndarray:
    d = worker_dir()
    for name in ("probe_face.jpg", "probe_face.png"):
        p = (d / name) if d is not None else None
        if p is not None and p.is_file():
            img = cv2.imdecode(np.fromfile(str(p), dtype=np.uint8), cv2.IMREAD_COLOR)
            if img is not None:
                return img
    h = np.zeros((480, 640, 3), dtype=np.uint8)
    cv2.ellipse(h, (320, 240), (120, 160), 0, 0, 360, (200, 170, 140), -1)
    cv2.circle(h, (280, 200), 12, (40, 40, 40), -1)
    cv2.circle(h, (360, 200), 12, (40, 40, 40), -1)
    cv2.ellipse(h, (320, 300), (45, 18), 0, 0, 360, (70, 70, 90), -1)
    return h


def worker_log_path() -> Path:
    TOOL_RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    return TOOL_RUNTIME_DIR / "mediapipe_worker.log"
