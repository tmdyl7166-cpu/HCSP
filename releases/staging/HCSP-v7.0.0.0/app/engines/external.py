"""外部插件接口：用户自行取得授权的引擎可以按配置注册，不改核心代码。

安全模型（P1-3）
----------------
外部插件 = 本机任意命令执行入口，因此默认关闭，并强制"来源哈希锁定"：

* ``enabled`` 缺省为 ``false``，必须在 ``plugins.json`` 中显式写 ``true``；
* ``trusted_sha256`` 必须填写被执行的程序/脚本的 SHA256，运行时重新计算比对，
  不匹配则拒绝执行（防止配置或文件被替换后静默执行）；
* 不提供命令白名单以外的"解释器直通"：``.py`` 插件会被 ``sys.executable`` 执行，
  哈希校验针对脚本本身而不是 python.exe。

协议（最小可用，跨语言）：
1. 宿主把输入图写到 `workdir/input.png`，再写 `workdir/request.json`：
   {\"engine\": \"...\", \"input\": \"...\", \"output\": \"...\", \"params\": {...}}
2. 外部程序读取 request.json，把结果图写到 request.json 里的 output 路径；
   可选写 `result.json`（任意字段，会被合并进返回值）。
3. 命令退出码非 0、超时、没有输出图，都视为失败并给出中文原因。

配置位于 `Models/external/plugins.json`，示例见同目录 `plugins.json.example`。
注意：外部引擎的许可由其提供方声明；宿主只负责按 `commercial_allowed` 做商用门禁，
不替代用户核查授权。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

import cv2
from pathlib import Path
from typing import Any

from ..core.media import imread_unicode, imwrite_unicode

import numpy as np

from ..core.paths import CACHE_DIR, MODELS_DIR
from .base import Engine, EngineError, EngineSpec
from ..core.error_log import note_swallowed

EXTERNAL_DIR = MODELS_DIR / "external"
EXTERNAL_MANIFEST = EXTERNAL_DIR / "plugins.json"


def _sha256_file(path: Path, chunk: int = 1048576) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            buf = f.read(chunk)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


def _resolve_command(command: str) -> str:
    raw = os.path.expandvars(os.path.expanduser(str(command or "").strip()))
    if not raw:
        return ""
    found = shutil.which(raw)
    if found:
        return found
    p = Path(raw)
    return str(p) if p.exists() else ""


class ExternalEngine(Engine):
    """配置驱动的外部命令插件；`run` 通过临时目录与 JSON 协议交换数据。"""

    def __init__(self, cfg: dict) -> None:
        self.cfg = dict(cfg)
        raw_command = str(self.cfg.get("command") or "")
        self.args = [str(a) for a in (self.cfg.get("args") or [])]
        py_script = ""
        if raw_command.lower().endswith((".py", ".pyw")) and Path(
                os.path.expandvars(os.path.expanduser(raw_command))).exists():
            py_script = os.path.expandvars(os.path.expanduser(raw_command))
            self.command = sys.executable
            self.args = [py_script] + self.args
            self.target_file = py_script
        else:
            self.command = _resolve_command(raw_command) or raw_command
            self.target_file = self.command
        self.expected_sha256 = str(
            self.cfg.get("trusted_sha256") or self.cfg.get("sha256") or "").strip().lower()
        self.timeout = max(1, int(self.cfg.get("timeout") or 120))
        self.enabled = bool(self.cfg.get("enabled", False))
        self.spec = EngineSpec(
            id=str(self.cfg.get("id") or ""),
            name=str(self.cfg.get("name") or self.cfg.get("id") or "外部插件"),
            capability=str(self.cfg.get("capability") or "external"),
            source=str(self.cfg.get("source") or "用户提供的外部引擎"),
            license_note=str(self.cfg.get("license") or "未声明"),
            desc=str(self.cfg.get("desc") or "由配置注册的外部引擎"),
            inputs=list(self.cfg.get("inputs") or ["画面"]),
            outputs=list(self.cfg.get("outputs") or ["画面"]),
            cost=str(self.cfg.get("cost") or "取决于外部程序"),
            version=str(self.cfg.get("version") or ""),
            fallback=str(self.cfg.get("fallback") or ""),
            model_key=str(self.cfg.get("model_key") or ""),
            hot_swap=False,
        )
        self.commercial_allowed = bool(self.cfg.get("commercial_allowed", False))

    # ------------------------------------------------------------------
    def trust_error(self) -> str:
        """来源校验：默认关闭 + 哈希锁定；返回中文原因，空串表示通过。"""
        if not self.enabled:
            return "外部插件未启用（默认关闭；需在 plugins.json 中显式 enabled=true）"
        if not self.target_file or not Path(self.target_file).exists():
            return f"外部程序不存在：{self.cfg.get('command') or '未配置 command'}"
        if not self.expected_sha256:
            return ("外部插件缺少来源校验哈希（trusted_sha256）；"
                    "请先核对程序后把 SHA256 写入配置，否则拒绝执行")
        try:
            actual = _sha256_file(Path(self.target_file))
        except OSError as exc:
            return f"读取外部程序失败：{exc}"
        if actual.lower() != self.expected_sha256:
            return (f"外部插件哈希不一致（配置 {self.expected_sha256[:12]}…，"
                    f"当前 {actual[:12]}…），已拒绝执行")
        return ""

    def blocked_reason(self) -> str:
        trust = self.trust_error()
        if trust:
            return trust
        if self.spec.model_key:
            return super().blocked_reason()
        return ""

    def license_meta(self) -> dict:
        if self.spec.model_key:
            return super().license_meta()
        return {"license": self.spec.license_note, "commercial_allowed": self.commercial_allowed,
                "license_status": "ok", "license_detail": "外部插件许可由配置声明"}

    def available(self) -> tuple[bool, str]:
        blocked = self.blocked_reason()
        if blocked:
            return False, blocked
        return True, "外部插件已就绪（来源哈希校验通过）"

    # ------------------------------------------------------------------
    def _substitute(self, text: str, workdir: Path, request: Path, inp: Path, out: Path) -> str:
        return (text.replace("{request}", str(request))
                .replace("{input}", str(inp))
                .replace("{output}", str(out))
                .replace("{workdir}", str(workdir))
                .replace("{python}", sys.executable))

    def run(self, image: np.ndarray | None = None, input_path: str = "",
            output_path: str = "", **kwargs: Any) -> dict:
        blocked = self.blocked_reason()
        if blocked:
            raise EngineError(self.spec.id, blocked)
        if not self.command or not Path(self.command).exists():
            raise EngineError(self.spec.id, "外部程序不存在")

        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        workdir = Path(tempfile.mkdtemp(prefix=f"external_{self.spec.id}_", dir=str(CACHE_DIR)))
        inp = workdir / "input.png"
        out = Path(output_path) if output_path else workdir / "output.png"
        if image is not None:
            if not imwrite_unicode(inp, image):
                raise EngineError(self.spec.id, f"输入图写入失败（路径含中文或磁盘不可写）：{inp}")
        elif input_path:
            inp = Path(input_path)
        else:
            raise EngineError(self.spec.id, "外部插件需要 image 或 input_path")
        request = workdir / "request.json"
        request.write_text(json.dumps({
            "engine": self.spec.id, "input": str(inp), "output": str(out),
            "params": {k: v for k, v in kwargs.items() if isinstance(
                v, (str, int, float, bool, list, dict, type(None)))},
        }, ensure_ascii=False, indent=2), "utf-8")
        argv = [self.command] + [self._substitute(a, workdir, request, inp, out) for a in self.args]
        if not any("{request}" in a for a in self.args):
            argv.append(str(request))
        env = dict(os.environ)
        env.update({"HCSP_EXTERNAL": "1", "HCSP_REQUEST": str(request),
                    "HCSP_INPUT": str(inp), "HCSP_OUTPUT": str(out)})
        t0 = time.time()
        try:
            proc = subprocess.run(argv, cwd=str(workdir), env=env, capture_output=True,
                                  text=True, timeout=self.timeout)
        except subprocess.TimeoutExpired as exc:
            raise EngineError(self.spec.id, f"外部插件超时（>{self.timeout}s）") from exc
        except Exception as exc:
            raise EngineError(self.spec.id, f"外部插件启动失败：{exc}") from exc
        if proc.returncode != 0:
            tail = (proc.stderr or proc.stdout or "").strip().splitlines()
            raise EngineError(self.spec.id,
                              f"外部插件退出码 {proc.returncode}：{tail[-1] if tail else '无输出'}")
        if not out.exists():
            raise EngineError(self.spec.id, f"外部插件没有写出结果图：{out}")
        image_out = imread_unicode(out, cv2.IMREAD_UNCHANGED)
        if image_out is None:
            raise EngineError(self.spec.id, f"外部插件结果图无法解码（路径含中文或格式不支持）：{out}")
        result = {"image": image_out,
                  "seconds": round(time.time() - t0, 3), "external": True,
                  "engine": self.spec.id}
        rj = workdir / "result.json"
        if rj.exists():
            try:
                extra = json.loads(rj.read_text("utf-8"))
                if isinstance(extra, dict):
                    result.update(extra)
            except Exception as exc:
                note_swallowed('app/engines/external.py:214 ExternalEngine.run', exc)
        if result.get("image") is None:
            raise EngineError(self.spec.id, "外部插件写出的是无法读取的图片")
        return result


def load_external_plugins(path: Path | None = None) -> list[ExternalEngine]:
    """读取配置并返回外部插件对象；配置缺失/格式错误返回空列表，不影响内置插件。"""
    p = Path(path or EXTERNAL_MANIFEST)
    try:
        raw = json.loads(p.read_text("utf-8"))
    except Exception:
        return []
    entries = raw.get("plugins") if isinstance(raw, dict) else None
    if not isinstance(entries, list):
        return []
    out: list[ExternalEngine] = []
    for cfg in entries:
        if not isinstance(cfg, dict) or not str(cfg.get("id") or "").strip():
            continue
        try:
            out.append(ExternalEngine(cfg))
        except Exception:
            continue
    return out
