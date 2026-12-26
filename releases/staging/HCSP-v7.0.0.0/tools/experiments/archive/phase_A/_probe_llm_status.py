"""Phase A 临时探针：核实本地 LLM 四态（文件/完整性/服务/真实推理）。

ensure_installed 会启动本地 llama.cpp 服务并跑真实文字 + 视觉探针，
结束后 shutdown 回收进程。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.ai import llama_cpp_client as client  # noqa: E402


def progress(text: str, pct: float, done: int, total: int) -> None:
    print(f"[{pct:5.1f}%] {text}")


ok, msg = client.ensure_installed(progress=progress)
print("ensure_installed:", ok, msg)

status = client.get_status(verify_hash=True, check_server=True, probe_inference=True)
flat = {k: v for k, v in status.items() if not isinstance(v, (dict, list))}
print(json.dumps(flat, ensure_ascii=False, indent=1, default=str))

try:
    client.shutdown()
except Exception as exc:  # noqa: BLE001
    print("shutdown:", type(exc).__name__, exc)
