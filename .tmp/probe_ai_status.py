"""第二阶段补充：基础分析 AI / 云端作图 AI / 本地生成模型可用性分界实测。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
EVID = ROOT / "validation" / "evidence" / "stage2_model_acceptance_2026-12-24"

report: dict = {"llama_local": {}, "cloud_image_api": {}, "local_generation": {},
                 "model_service": {}}

# 1. llama.cpp / Qwen3-VL 本地基础分析
try:
    from app.ai import llama_cpp_client
    st = llama_cpp_client.get_status(verify_hash=False, check_server=False,
                                     probe_inference=False)
    report["llama_local"] = st
    report["llama_local"]["package_llama_cpp_importable"] = \
        getattr(llama_cpp_client, "_LLAMA_CPP_AVAILABLE", None)
    # 目录实物
    llama_dir = ROOT / "Models" / "llama"
    report["llama_local"]["dir_tree"] = [
        str(p.relative_to(ROOT)) for p in llama_dir.rglob("*") if p.is_file()
    ] if llama_dir.exists() else "目录不存在"
except Exception as exc:
    report["llama_local"] = {"error": f"{type(exc).__name__}: {exc}"}

# 2. 云端作图 AI：密钥/激活/模型列表配置（不联网扣费）
try:
    from app.core import image_ai
    report["cloud_image_api"] = {
        "api_status": image_ai.api_status(),
        "selected": list(image_ai.selected()),
        "local_status": image_ai.local_status(),
    }
    # 逐个 readiness（不发起真实生成）
    ready = {}
    for item in image_ai.api_types():
        ok, msg = image_ai.readiness(item.key)
        ready[item.key] = {"ready": ok, "message": msg}
    report["cloud_image_api"]["readiness"] = ready
except Exception as exc:
    report["cloud_image_api"] = {"error": f"{type(exc).__name__}: {exc}"}

# 3. 本地生成模型（FLUX/Wan）目录与后端
try:
    from app.core import model_download
    gen_dir = ROOT / "Models" / "generation"
    report["local_generation"] = {
        "catalog": [{"key": g.key, "label": g.label, "components": list(g.components),
                     "folder": g.folder, "files": [f for f, _ in g.files]}
                    for g in model_download.catalog()],
        "dir_tree": [str(p.relative_to(ROOT)) for p in gen_dir.rglob("*") if p.is_file()]
        if gen_dir.exists() else "目录不存在",
        "verify": {g.key: model_download.verify(g.key) for g in model_download.catalog()},
        "backend_note": "model_service._generation_record 硬编码 available=False；"
                        "未接入本地推理后端，下载/登记不等于可生成",
    }
except Exception as exc:
    report["local_generation"] = {"error": f"{type(exc).__name__}: {exc}"}

# 4. 统一模型服务视图
try:
    from app.core.model_service import service
    report["model_service"] = service.status()
    report["model_service"]["records"] = service.registry()
except Exception as exc:
    report["model_service"] = {"error": f"{type(exc).__name__}: {exc}"}

(EVID / "ai_generation_status.json").write_text(
    json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
print(f"\n[证据] {EVID / 'ai_generation_status.json'}")
