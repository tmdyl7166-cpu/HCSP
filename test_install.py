#!/usr/bin/env python3
from __future__ import annotations

import json
import hashlib
import os
from app.core import models
import sys
from pathlib import Path
import json
import hashlib
import os
import sys
from pathlib import Path

"""HCSP 模型安装与就绪检测工具

Usage:
    python test_install.py

输出五个部分：
1. 环境检查
2. 模型清单
3. 模型栈状态
4. 失败原因
5. 最终结果
"""

def env_check() -> dict:
    root = Path(__file__).resolve().parents[1]
    return {
        "python_version": sys.version.split()[0],
        "os_name": os.name,
        "project_root": str(root),
        "models_dir": str(root / "Models"),
        "onnx_available": False,
        "cv2_available": False,
        "provider": "",
    }

def model_check() -> list[dict]:
    """检查每个模型的安装状态、完整性、SHA256 和许可状态。"""
    results = []
    for item in models.MODEL_ITEMS:
        path = models._active_path(item)
        expected_size = models._expected_size(item)

        # 文件存在性
        exists = path.exists()

        # 文件完整性（大小 >= 92% 期望值）
        if exists:
            actual_size = path.stat().st_size
            size_ok = actual_size >= int(expected_size * 0.92)
        else:
            actual_size = 0
            size_ok = False

        # SHA256 状态
        checksums_path = Path("/workspaces/HCSP/Models/checksums.json")
        sha_status = "unknown"
        sha_detail = ""

        if checksums_path.exists():
            try:
                manifest = json.loads(checksums_path.read_text("utf-8"))
                stored_hash = manifest.get(item.key, "")
                if stored_hash:
                    if not exists:
                        sha_status = "missing"
                        sha_detail = "清单有基准但文件不存在"
                    else:
                        try:
                            h = hashlib.sha256()
                            with open(path, "rb") as f:
                                while True:
                                    buf = f.read(4 * 1048576)
                                    if not buf:
                                        break
                                    h.update(buf)
                            actual_hash = h.hexdigest()
                            if actual_hash.lower() == stored_hash.lower():
                                sha_status = "ok"
                            else:
                                sha_status = "mismatch"
                                sha_detail = f"清单 {stored_hash[:12]}…，实际 {actual_hash[:12]}…"
                        except Exception as exc:
                            sha_status = "error"
                            sha_detail = f"读取失败: {exc}"
                else:
                    sha_status = "recorded"
                    sha_detail = "首次记录哈希（TOFU）"
            except Exception:
                sha_status = "unknown"
                sha_detail = "无法读取清单"

        # 许可状态
        from app.core.models import license_status
        lic = license_status(item.key)

        results.append({
            "key": item.key,
            "name": item.name,
            "required": item.required,
            "version": item.version,
            "actual_path": str(path) if exists else "",
            "actual_size": actual_size,
            "expect_size": expected_size,
            "size_ok": size_ok,
            "sha_status": sha_status,
            "sha_detail": sha_detail,
            "license_status": lic.get("status", "unknown"),
            "license_detail": lic.get("detail", ""),
        })
    return results

def model_stack_state() -> dict:
    """检查模型栈状态：YuNet、ArcFace、Inswapper、EMAP、GFPGAN。"""
    from app.core.swap import EMAP_PATH, SwapEngine

    eng = SwapEngine()
    status = eng.status

    # 检查模型是否缺失
    missing = models.missing_required()

    # EMAP 状态
    emap_exists = EMAP_PATH.exists()
    emap_valid = False
    if emap_exists:
        try:
            import numpy as np
            emap_data = np.load(str(EMAP_PATH)).astype(np.float32)
            emap_valid = (
                emap_data.shape == (512, 512)
                and not np.any(np.isnan(emap_data))
                and not np.any(np.isinf(emap_data))
            )
        except Exception:
            emap_valid = False

    # 模型加载状态
    arcface_loaded = "arcface" in eng._sessions
    inswapper_loaded = "inswapper" in eng._sessions

    return {
        "missing_models": [m.name for m in missing],
        "emu_ready": status.swap_ready,
        "arcface_loaded": arcface_loaded,
        "inswapper_loaded": inswapper_loaded,
        "emap_exists": emap_exists,
        "emap_valid": emap_valid,
        "engine_detail": status.detail,
        "engine_reason": status.reason,
    }

def main():
    root = Path(__file__).resolve().parents[1]
    models_dir = root / "Models"

    # 第一部分：环境检查
    env = env_check()

    # 第二部分：模型清单
    models_info = model_check()

    # 第三部分：模型栈状态
    stack = model_stack_state()

    # 第四部分：失败原因
    failures = []
    for m in models_info:
        if not m["actual_path"]:
            failures.append({
                "模型": m["name"],
                "阶段": "文件检查",
                "原因": "模型文件不存在",
                "影响基础换脸": "是" if m["required"] else "否",
                "推荐": "前往「设置 → 模型管理」点「检查随包模型」或重新安装",
            })
        elif not m["size_ok"]:
            failures.append({
                "模型": m["name"],
                "阶段": "完整性检查",
                "原因": f"文件大小 {m['actual_size']} bytes < {int(m['expect_size'] * 0.92)} bytes (92% 阈值)",
                "影响基础换脸": "是" if m["required"] else "无（可选模型）",
                "推荐": "重新下载或修复模型文件",
            })
        elif m["sha_status"] in ("mismatch", "error", "missing"):
            failures.append({
                "模型": m["name"],
                "阶段": "SHA256校验",
                "原因": m["sha_detail"] or m["sha_status"],
                "影响基础换脸": "是" if m["required"] else "无（可选模型）",
                "推荐": "重新校验或更新 checksums.json",
            })

    # 第五部分：最终结果
    all_required_installed = all(
        m["size_ok"] for m in models_info if m["required"]
    )
    all_hash_ok = all(
        m["sha_status"] in ("ok", "recorded") for m in models_info
    )
    emap_ok = stack["emap_valid"] or not any(
        m["key"] == "inswapper" and m["required"] for m in models_info
    )

    # 判断最终状态
    if not all_required_installed:
        final_result = "FAIL"
        final_detail = "必需模型缺失或不完整"
    elif not all_hash_ok:
        final_result = "FAIL"
        final_detail = "模型哈希校验失败"
    elif not stack["emu_ready"]:
        final_result = "FAIL"
        final_detail = f"换脸引擎就绪失败: {stack['engine_reason']}"
    elif not emap_ok:
        final_result = "FAIL"
        final_detail = "EMAP 文件无效或缺失（需 inswapper 模型族）"
    else:
        final_result = "PASS"
        final_detail = "所有检查通过，模型已就绪"

    # 输出
    print("=" * 60)
    print("HCSP 模型安装与就绪检测报告")
    print("=" * 60)

    # 第一部分：环境检查
    print("\n【第一部分：环境检查】")
    print(f"  Python 版本: {env['python_version']}")
    print(f"  操作系统: {env['os_name']}")
    print(f"  项目根目录: {env['project_root']}")
    print(f"  模型目录: {env['models_dir']}")

    # 尝试导入 ONNX 和 OpenCV
    try:
        import onnxruntime as ort
        env["onnx_available"] = True
        providers = list(ort.get_available_providers())
        env["provider"] = ", ".join(providers)
        print(f"  ONNX Runtime 可用: 是")
        print(f"  可用 Provider: {env['provider']}")
    except ImportError:
        print(f"  ONNX Runtime 可用: 否")

    try:
        import cv2
        env["cv2_available"] = True
        print(f"  OpenCV 可用: 是")
    except ImportError:
        print(f"  OpenCV 可用: 否")

    # 第二部分：模型清单
    print("\n【第二部分：模型清单】")
    col_names = ["key", "name", "required", "version", "actual_path", "actual_size", "expect_size", "size_ok", "sha_status", "license_status"]
    widths = [10, 12, 8, 8, 30, 12, 12, 8, 15, 12]
    header = " | ".join(f"{{:<{w}}}" for w in widths)
    print(header.format(*col_names))
    print("-" * (sum(widths) + 9 * 3))

    for m in models_info:
        row = [m[cn] for cn in col_names]
        print(header.format(*row))

    # 第三部分：模型栈状态
    print("\n【第三部分：模型栈状态】")
    print(f"  YuNet 缺失: {'是' if any(m['key'] == 'yunet' and not m['size_ok'] for m in models_info) else '否'}")
    print(f"  ArcFace 缺失: {'是' if any(m['key'] == 'arcface' and not m['size_ok'] for m in models_info) else '否'}")
    print(f"  Inswapper 缺失: {'是' if any(m['key'] == 'inswapper' and not m['size_ok'] for m in models_info) else '否'}")
    print(f"  GFPGAN 缺失: {'是' if any(m['key'] == 'gfpgan' and not m['size_ok'] for m in models_info) else '否'}")
    print(f"  基础换脸文件栈状态: {'就绪' if all_required_installed else '未就绪'}")
    print(f"  模型加载状态: {'就绪' if stack['emu_ready'] else '未就绪'}")
    print(f"  EMAP 文件: {'存在' if stack['emap_exists'] else '不存在'} {'（有效)' if stack['emap_valid'] else '（无效/缺失)'}")
    print(f"  换脸引擎最终状态: {final_result} - {final_detail}")

    # 第四部分：失败原因
    print("\n【第四部分：失败原因】")
    if failures:
        for f in failures:
            print(f"  模型: {f['模型']}")
            print(f"  阶段: {f['阶段']}")
            print(f"  原因: {f['原因']}")
            print(f"  影响基础换脸: {f['影响基础换脸']}")
            print(f"  推荐: {f['推荐']}")
            print()
    else:
        print("  无失败项")

    # 第五部分：最终结果
    print("\n【第五部分：最终结果】")
    print(f"  结果: {final_result}")
    print(f"  详情: {final_detail}")
    print("=" * 60)

    # 返回退出码
    exit_code_map = {
        "PASS": 0,
        "FAIL": 1,
        "PARTIAL": 2,
        "SKIP": 3,
    }
    sys.exit(exit_code_map.get(final_result, 1))


if __name__ == "__main__":
    main()
