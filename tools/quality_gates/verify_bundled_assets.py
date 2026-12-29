"""发布前自检：确认“除 Ollama 与 Ollama 大模型外，全部随包内置”。

检查项：
1. 8 个随包模型/清单文件齐全，``versions.json`` 的 SHA256 与体积一致；
2. ``inswapper_emap.npy`` 与 OpenCV 人脸检测文件齐全；
3. 随包静态 ffmpeg 可执行，且优先于系统 PATH；
4. OBS 虚拟摄像头 DLL、功能说明书、许可清单齐全；
5. 主程序/安装器 spec 仍会收集 imageio-ffmpeg、vendor 与 Models；
6. 运行时模型安装入口不包含 download/urlopen 调用（不会偷偷联网）。
7. 双轨策略：换脸核心模型随包；十项可选增强工具的下载只允许出现在
   ``app/core/tools/net_download.py``，安装包 [Files] 不得复制用户数据 Tools 目录。

用法：
    .\\.venv\\Scripts\\python.exe -m tools.verify_bundled_assets
    .\\.venv\\Scripts\\python.exe -m tools.verify_bundled_assets --json
"""
from __future__ import annotations

import argparse
import json
import runpy
import subprocess
import sys
from pathlib import Path

import tools.model_management.stamp_model_hashes as sm
sha256_file = sm.sha256_file  # noqa: F811 - override with module-level reference

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 确保 Models 目录指向项目根目录下的 Models，而不是 tools 下的 Models
_PROJECT_ROOT = ROOT
_MODELS_DIR = _PROJECT_ROOT / "Models"

# 覊_model_management 模块计算的 Models 目录可能不正确，
# 使用项目根目录下的 Models 代替
import tools.model_management.stamp_model_hashes as sm
sm.MODELS = _MODELS_DIR
sm.MANIFEST = _MODELS_DIR / "versions.json"
# 使用项目级 resolve 函数（基于 ROOT / Models），而不是模块内部计算的
def resolve(rel: str) -> Path:
    """Resolve model path relative to project Models directory."""
    return _MODELS_DIR / rel.lstrip("./")
sm.resolve = resolve  # noqa: F811 - override with project-level resolve

EXPECTED_MODELS = (
    "face_detection_yunet_2023mar.onnx",
    "insightface/arcface_w600k_r50.onnx",
    "inswapper_128.onnx",
    "gfpgan_1.4.onnx",
)
EXPECTED_EXTRA = (
    "inswapper_emap.npy",
    "opencv_faces/deploy.prototxt",
    "opencv_faces/res10_300x300_ssd_iter_140000.caffemodel",
)

results: list[dict] = []


def check(ok: bool, name: str, detail: str) -> None:
    results.append({"ok": bool(ok), "name": name, "detail": str(detail)})
    print(("  PASS  " if ok else "  FAIL  ") + f"{name}：{detail}")


def _sha(path: Path) -> str:
    try:
        return sha256_file(path)
    except Exception as exc:
        return f"读取失败：{exc}"


_MANIFEST_PATH = _MODELS_DIR / "versions.json"

def check_models() -> None:
    data = json.loads(_MANIFEST_PATH.read_text("utf-8"))
    # 一个 key 现在可能有多个版本（如 gfpgan 下的 CodeFormer 工具版本），
    # 必须逐版本匹配，不能只保留最后一个，否则会把随包基线模型判成未登记。
    rows: list[tuple[str, dict]] = []
    for key, block in sorted((data.get("models") or {}).items()):
        for ver in block.get("versions") or []:
            rows.append((key, ver))
    for rel in EXPECTED_MODELS:
        hit = next(((k, v) for k, v in rows if str(v.get("path", "")).endswith(rel)), None)
        if hit is None:
            check(False, f"模型清单 {rel}", "versions.json 未登记")
            continue
        key, ver = hit
        path = resolve(str(ver.get("path") or ""))
        if not path.is_file():
            check(False, f"随包模型 {key}", f"文件缺失：{path}")
            continue
        digest = _sha(path)
        size = path.stat().st_size
        expected = str(ver.get("sha256") or "")
        expected_size = int(ver.get("size") or 0)
        check(bool(expected), f"SHA256 {key}",
              "已回填" if expected else "为空，请运行 tools.stamp_model_hashes")
        check(expected.lower() == digest.lower(), f"哈希一致 {key}",
              "一致" if expected.lower() == digest.lower()
              else f"清单 {expected[:12]}… / 实际 {digest[:12]}…")
        check(expected_size == size, f"体积一致 {key}",
              f"{size / 1048576:.1f} MB" if expected_size == size
              else f"清单 {expected_size} / 实际 {size}")

    for rel in EXPECTED_EXTRA:
        path = sm.MODELS / rel
        if not path.is_file():
            check(False, f"随包资源 {rel}", "文件缺失")
            continue
        check(path.stat().st_size > 1024, f"随包资源 {rel}",
              f"{path.stat().st_size / 1048576:.1f} MB")


def check_tools() -> None:
    from app.core import audio
    exe = audio.ffmpeg_exe()
    path = Path(exe) if exe else None
    check(bool(path and path.is_file()), "静态 ffmpeg", exe or "未找到")
    bundled = bool(path and "imageio_ffmpeg" in str(path).lower())
    check(bundled, "ffmpeg 优先随包",
          "imageio-ffmpeg" if bundled else f"落到系统路径：{exe}")
    if path and path.is_file():
        try:
            p = subprocess.run([str(path), "-version"], capture_output=True, text=True,
                               timeout=15)
            first = (p.stdout or p.stderr or "").splitlines()[:1]
            check(p.returncode == 0 and bool(first), "ffmpeg 可执行",
                  first[0] if first else f"返回码 {p.returncode}")
        except Exception as exc:
            check(False, "ffmpeg 可执行", f"调用失败：{exc}")

    dll = ROOT / "vendor" / "obs-virtualcam" / "obs-virtualcam-module64.dll"
    check(dll.is_file() and dll.stat().st_size > 0, "OBS 虚拟摄像头 DLL",
          f"{dll.stat().st_size} 字节" if dll.is_file() else "文件缺失")
    for rel in ("app/resources/功能说明书.html",
                "app/resources/certs/AmazonRootCA1.pem",
                "app/resources/licenses/manifest.json",
                "app/resources/icons/overview.svg",
                "app/resources/icons/ai.svg",
                "app/resources/icons/ar.svg",
                "app/resources/icons/outputs.svg",
                "app/resources/icons/camera.svg",
                "app/resources/icons/settings.svg"):
        path = ROOT / rel
        check(path.is_file(), f"内置资源 {rel}", "存在" if path.is_file() else "文件缺失")
    from app.core import net_ssl
    from app.core.paths import APP_VERSION
    pem = net_ssl.load_extra_ca_pem()
    check(bool(pem), "Amazon Root CA 1 PEM 有效",
          f"{len(pem)} 字节" if pem else "缺失或格式无效")
    html_path = ROOT / "app" / "resources" / "功能说明书.html"
    if html_path.is_file():
        html_text = html_path.read_text("utf-8", errors="ignore")
        check(f"v{APP_VERSION}" in html_text, "功能说明书版本与 APP_VERSION 一致",
              f"v{APP_VERSION}" if f"v{APP_VERSION}" in html_text else f"缺少 v{APP_VERSION}")


def check_packaging() -> None:
    app_spec = (ROOT / "packaging" / "app.spec").read_text("utf-8")
    check('collect_data_files("imageio_ffmpeg")' in app_spec,
          "app.spec 收集 imageio-ffmpeg", "已配置")
    check('"vendor" / "obs-virtualcam"' in app_spec, "app.spec 收集虚拟摄像头", "已配置")
    check('"app/resources/certs"' in app_spec, "app.spec 收集根证书", "已配置")
    check('"app/resources/icons"' in app_spec, "app.spec 收集 SVG 图标", "已配置")
    check('"PySide6.QtSvg"' in app_spec, "app.spec 收集 QtSvg", "已配置")
    onedir_spec = (ROOT / "packaging" / "app_onedir.spec").read_text("utf-8")
    check('"app/resources/icons"' in onedir_spec, "app_onedir.spec 收集 SVG 图标", "已配置")
    check('"PySide6.QtSvg"' in onedir_spec, "app_onedir.spec 收集 QtSvg", "已配置")
    installer_spec = (ROOT / "packaging" / "installer.spec").read_text("utf-8")
    check('PAYLOAD / "Models"' in installer_spec, "installer.spec 收集 Models", "已配置")

    ns = runpy.run_path(str(ROOT / "packaging" / "build_release.py"))
    bundled = set(ns.get("MODEL_BUNDLE_FILES") or ())
    manifest = json.loads((ROOT / "packaging" / "model_manifest.json").read_text("utf-8"))
    expected = {str(e["relative_path"]) for e in manifest.get("models", [])
                if e.get("bundled")}
    missing = sorted(expected - bundled)
    extra = sorted(bundled - expected - {"Models/versions.json"})
    check(not missing, "build_release 随包清单与 manifest 一致",
          "一致" if not missing else "缺少：" + "、".join(missing))
    check(not extra, "build_release 随包清单无多余条目",
          "无多余" if not extra else "多余：" + "、".join(extra))


def check_runtime_policy() -> None:
    from app.core import model_install
    check(model_install.RUNTIME_DOWNLOADS is False, "运行时下载开关", "已关闭")
    for fn in (model_install.install_swap, model_install.install_restore,
               model_install.install_detection):
        names = set(fn.__code__.co_names)
        bad = names & {"download", "urlopen", "urlretrieve", "Request"}
        check(not bad, f"{fn.__name__} 不联网",
              "未引用下载函数" if not bad else f"仍引用：{bad}")


def check_tool_layer() -> None:
    """双轨策略：换脸核心模型必须随包；可选增强工具统一走 tools 治理层运行时补齐。"""
    from app.core.tools import download_coordinator, tool_manifest, tool_registry

    specs = tool_manifest.TOOL_SPECS
    check(len(specs) == 10, "增强工具注册数量", f"{len(specs)} 项")
    problems = tool_manifest.structural_problems()
    check(not problems, "工具清单结构自检",
          "通过" if not problems else "；".join(problems))
    states = tool_registry.STATE_LABELS
    check(len(states) == 11, "工具状态机 11 态", f"{len(states)} 态：{'/'.join(states)}")
    reg = tool_registry.ToolRegistry()
    road = reg.state_path
    from app.core.paths import USER_DATA_ROOT
    check(str(road).startswith(str(USER_DATA_ROOT)),
          "工具状态文件位于用户数据目录", str(road))
    check(callable(download_coordinator.coordinator().submit), "下载串行协调器可用",
          "submit/run_exclusive 已提供")

    # 运行时联网必须集中在 tools 层，主换脸链路不得新增下载调用
    tools_pkg = ROOT / "app" / "core" / "tools"
    net_files = [p.name for p in tools_pkg.glob("*.py")
                 if any(tok in p.read_text("utf-8")
                        for tok in ("urlopen(", "urlretrieve(", "Request("))]
    check(net_files == ["net_download.py"], "联网实现集中在 net_download.py",
          "、".join(net_files) or "未发现")

    installer = (ROOT / "packaging" / "installer.iss").read_text("utf-8-sig")
    source_lines = [ln for ln in installer.splitlines()
                    if not ln.strip().startswith(";")]
    has_tools = any("\\Tools" in ln.replace("\\\\", "\\") for ln in source_lines)
    check(not has_tools, "安装器不复制用户数据 Tools 目录",
          "未引用" if not has_tools else "发现 Tools 源条目")
    auto = [p for p in tool_manifest.TOOL_SPECS if p.needs_download]
    check(all(p.asset_state in ("candidate", "locked") for p in auto),
          "待下载工具资产状态合法",
          f"{len(auto)} 项：" + "、".join(f"{p.tool_id}={p.asset_state}" for p in auto))


def main() -> int:
    parser = argparse.ArgumentParser(description="校验随包资源与离线策略")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    args = parser.parse_args()

    print(f"随包资源自检：{ROOT}")
    check_models()
    check_tools()
    check_packaging()
    check_runtime_policy()
    check_tool_layer()

    failed = [r for r in results if not r["ok"]]
    if args.json:
        print(json.dumps({"ok": not failed, "total": len(results),
                          "failed": failed, "results": results},
                         ensure_ascii=False, indent=2))
    print(f"\n结果：{len(results) - len(failed)}/{len(results)} 通过")
    if failed:
        print("未通过项：")
        for row in failed:
            print(f"  - {row['name']}：{row['detail']}")
        return 1
    print("结论：除 Ollama 与 Ollama 大模型外，随包资源齐全，运行时不下载。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
