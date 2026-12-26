"""模型热更换/坏版本回滚真实测试（不重启进程）。

使用 inswapper v1/v2 两份同 SHA 副本验证在线切换；再注入一个“哈希正确但文件损坏”
的版本，验证加载失败时 active 版本不变并返回 rolled_back。
"""
from __future__ import annotations

import hashlib
import json
import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core import models
from app.core.model_manager import ModelManager, ModelError


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    src_manifest = ROOT / "Models" / "versions.json"
    data = json.loads(src_manifest.read_text("utf-8"))
    tmp = Path(tempfile.mkdtemp(prefix="hcsp_hotswap_"))
    # v2 夹具：与 v1 同一份权重（硬链接省空间），只换路径/版本号
    src_model = models.item_by_key("inswapper").path
    if not src_model.exists():
        print(f"缺少换脸模型文件：{src_model}")
        return 3
    v2_file = tmp / "inswapper_v2.onnx"
    try:
        os.link(src_model, v2_file)
    except OSError:
        shutil.copyfile(src_model, v2_file)
    data["models"]["inswapper"]["versions"].append({
        "version": "v2", "path": str(v2_file), "sha256": sha(v2_file),
        "size": v2_file.stat().st_size, "opset": 0, "compatible_engines": []})
    bad = tmp / "bad_inswapper.onnx"
    bad.write_bytes(b"not-an-onnx-model")
    bad_sha = sha(bad)
    data["models"]["inswapper"]["versions"].append({
        "version": "bad", "path": str(bad), "sha256": bad_sha,
        "size": bad.stat().st_size, "opset": 15, "compatible_engines": ["swap_faces"]})
    manifest = tmp / "versions.json"
    manifest.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    mm = ModelManager(manifest_path=manifest, log_path=tmp / "model_versions.log")
    results = {}

    t0 = time.time()
    try:
        ses1 = mm.load_model("inswapper", "v1")
        results["load_v1"] = {"ok": ses1 is not None, "seconds": round(time.time() - t0, 1)}
    except Exception as exc:
        results["load_v1"] = {"ok": False, "error": str(exc)}
        print(json.dumps(results, ensure_ascii=False, indent=2))
        return 2

    t1 = time.time()
    sw = mm.swap_model("inswapper", "v2")
    results["swap_v1_v2"] = {
        "ok": bool(sw.get("ok")) and sw.get("active") == "v2",
        "result": sw, "seconds": round(time.time() - t1, 1),
        "loaded": mm.loaded_versions().get("inswapper", []),
        "same_process": True,
    }
    try:
        ses2 = mm.session("inswapper")
        results["swap_v1_v2"]["session_ok"] = ses2 is not None
        import numpy as np
        feed = {"target": np.zeros((1, 3, 128, 128), dtype=np.float32),
                "source": np.zeros((1, 512), dtype=np.float32)}
        out = ses2.run(None, feed)
        results["swap_v1_v2"]["inference_after_swap"] = {
            "ok": bool(out) and tuple(out[0].shape)[:2] == (1, 3),
            "output_shape": list(out[0].shape) if out else None}
    except Exception as exc:
        results["swap_v1_v2"]["session_ok"] = False
        results["swap_v1_v2"]["session_error"] = str(exc)
    inf = results["swap_v1_v2"].get("inference_after_swap") or {}
    results["swap_v1_v2"]["ok"] = bool(results["swap_v1_v2"].get("ok")) and bool(inf.get("ok"))

    # 选择必须落盘，并且 entry()/active_path() 要和 current() 一致
    # （v4.6 修复：swap_model 只改了内存 _active，active_path 仍指向旧文件）
    reloaded = ModelManager(manifest_path=manifest, log_path=tmp / "model_versions.log")
    results["active_path_follows_swap"] = {
        "ok": mm.active_path("inswapper").name == v2_file.name
              and reloaded.current("inswapper") == "v2",
        "active_path": str(mm.active_path("inswapper")),
        "reloaded_current": reloaded.current("inswapper"),
    }

    t2 = time.time()
    rb = mm.swap_model("inswapper", "bad")
    results["bad_rollback"] = {
        "ok": rb.get("ok") is False and rb.get("rolled_back") is True
              and rb.get("active") == "v2" and mm.current("inswapper") == "v2",
        "result": rb, "seconds": round(time.time() - t2, 1),
        "active": mm.current("inswapper"),
    }
    log = (tmp / "model_versions.log").read_text("utf-8") if (tmp / "model_versions.log").exists() else ""
    results["log_events"] = [line for line in log.splitlines() if line.strip()]

    print(json.dumps(results, ensure_ascii=False, indent=2))
    ok = all(v.get("ok") for k, v in results.items() if isinstance(v, dict))
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
