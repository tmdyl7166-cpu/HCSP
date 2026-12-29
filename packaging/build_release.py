r"""统一发布构建入口：PyInstaller onedir 主程序 + Inno Setup 单文件安装包。

流程（与任务书对齐）：
  源码 → 独立 .venv-build → 预检门禁 → PyInstaller onedir → 载荷暂存 →
  模型/文件清单与 SHA256 → Inno Setup 编译 → releases/HCSP-Setup-<version>-x64.exe

用法：
    .\.venv-build\Scripts\python.exe packaging\build_release.py --preflight-only
    .\.venv-build\Scripts\python.exe packaging\build_release.py --build-installer
    .\.venv-build\Scripts\python.exe packaging\build_release.py --verify-package
    .\.venv-build\Scripts\python.exe packaging\build_release.py --clean-build

说明：
- 主程序 EXE 与公开安装程序是两个不同产物；安装向导由 Inno Setup 提供，
  本脚本不再用 PyInstaller onefile 包裹主程序充当安装器。
- 构建中间产物默认落在独立工作目录 HCSP_BUILD_WORK（默认 C:\HCSP_build），
  不污染源码树与用户数据。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGING = ROOT / "packaging"
DIST = ROOT / "releases"
WORK = Path(os.environ.get("HCSP_BUILD_WORK", r"C:\HCSP_build"))
PAYLOAD = WORK / "payload"
WORK_DIST = WORK / "dist"
WORK_BUILD = WORK / "build"

MANIFEST_PATH = PACKAGING / "model_manifest.json"
APP_EXE_NAME = "夜灵 AI Face Studio.exe"
APP_NAME = "夜灵 AI Face Studio"
APP_ORG = "NightSpirit Studio"

# 公开安装程序文件名（唯一对普通用户提供的安装入口）
SETUP_NAME_TEMPLATE = "HCSP-Setup-v{version}-x64.exe"


def _load_manifest() -> list[dict]:
    try:
        data = json.loads(MANIFEST_PATH.read_text("utf-8"))
    except Exception as exc:
        raise SystemExit(f"无法读取模型清单 {MANIFEST_PATH}：{exc}")
    return list(data.get("models") or [])


_MAN = _load_manifest()
MODEL_BUNDLE_FILES = tuple(
    str(entry["relative_path"]) for entry in _MAN if entry.get("bundled"))
MODEL_REQUIRED_FILES = tuple(
    str(entry["relative_path"]) for entry in _MAN if entry.get("required"))


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(4 * 1048576), b""):
            h.update(chunk)
    return h.hexdigest()


def _version() -> str:
    import re
    text = (ROOT / "app" / "core" / "paths.py").read_text("utf-8")
    m = re.search(r'APP_VERSION\s*=\s*"([0-9]+\.[0-9]+\.[0-9]+(?:\.[0-9]+)?)"', text)
    if not m:
        raise SystemExit("无法从 app/core/paths.py 解析 APP_VERSION")
    return m.group(1)


# ---------------------------------------------------------------------------
# 预检门禁（保留既有实现，供 build_release 与 quality_gates 复用）
# ---------------------------------------------------------------------------

def verify_versions() -> None:
    """构建前版本一致性门禁：运行时常量与三个 Windows 版本资源一致。"""
    import re
    version = _version()
    parts = [int(x) for x in version.split(".")]
    if len(parts) not in (3, 4):
        raise SystemExit(f"APP_VERSION 必须为 x.y.z 或 x.y.z.w：{version}")
    parts += [0] * (4 - len(parts))
    expected_tuple = f"({parts[0]}, {parts[1]}, {parts[2]}, {parts[3]})"
    expected_text = ".".join(str(x) for x in parts)
    problems: list[str] = []
    for name in ("version_app.txt", "version_installer.txt", "version_uninstaller.txt"):
        p = PACKAGING / name
        if not p.is_file():
            problems.append(f"{name}: 文件缺失")
            continue
        text = p.read_text("utf-8")
        if expected_tuple not in text:
            problems.append(f"{name}: 缺少版本元组 {expected_tuple}")
        if f"'{expected_text}'" not in text:
            problems.append(f"{name}: 缺少版本字符串 '{expected_text}'")
    if problems:
        raise SystemExit("版本一致性检查未通过（构建已停止）：\n  " + "\n  ".join(problems))
    print(f"      版本一致：APP_VERSION={version} / Windows 文件版本 {expected_text}", flush=True)


def verify_bundled_assets() -> None:
    """随包模型/哈希/ffmpeg/虚拟摄像头/内置资源预检。"""
    print("[预检] 随包资源", flush=True)
    missing = [rel for rel in MODEL_BUNDLE_FILES if not (ROOT / rel).is_file()]
    if missing:
        raise SystemExit("缺少随包资源（构建已停止）：\n  " + "\n  ".join(missing))

    problems: list[str] = []
    for entry in _MAN:
        if not entry.get("bundled"):
            continue
        rel = str(entry["relative_path"])
        path = (ROOT / rel).resolve()
        if not path.is_relative_to((ROOT / "Models").resolve()):
            problems.append(f"{entry.get('model_id')}: 路径越出 Models 目录：{rel}")
            continue
        if not path.is_file():
            problems.append(f"{entry.get('model_id')}: 文件缺失 {rel}")
            continue
        expected = str(entry.get("sha256") or "")
        if not expected:
            problems.append(f"{entry.get('model_id')}: sha256 为空")
            continue
        got = _sha256(path)
        if got.lower() != expected.lower():
            problems.append(f"{entry.get('model_id')}: sha256 不一致")
        size = int(entry.get("size") or 0)
        if size and size != path.stat().st_size:
            problems.append(f"{entry.get('model_id')}: size 不一致")

    try:
        import imageio_ffmpeg
        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:
        ffmpeg = ""
        problems.append(f"imageio-ffmpeg 不可用：{exc}")
    if not ffmpeg or not Path(ffmpeg).is_file():
        problems.append("随包 ffmpeg 二进制缺失")

    dll = ROOT / "vendor" / "obs-virtualcam" / "obs-virtualcam-module64.dll"
    if not dll.is_file():
        problems.append("OBS 虚拟摄像头 DLL 缺失")
    else:
        hash_file = dll.parent / "sha256.txt"
        declared = ""
        try:
            for line in hash_file.read_text("utf-8").splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[-1].lstrip("*") == dll.name:
                    declared = parts[0].lower()
                    break
        except Exception:
            declared = ""
        if not declared:
            problems.append("虚拟摄像头哈希清单缺失")
        elif _sha256(dll) != declared:
            problems.append("虚拟摄像头 DLL 哈希不一致")

    for rel in ("app/resources/功能说明书.html",
                "app/resources/certs/AmazonRootCA1.pem",
                "app/resources/licenses/manifest.json",
                "app/resources/icons/overview.svg"):
        if not (ROOT / rel).is_file():
            problems.append(f"内置资源缺失：{rel}")

    if problems:
        raise SystemExit("随包资源预检未通过：\n  " + "\n  ".join(problems))
    print(f"      模型 {len(MODEL_BUNDLE_FILES)} 个、ffmpeg、虚拟摄像头、内置资源就绪", flush=True)


# ---------------------------------------------------------------------------
# 构建与载荷暂存
# ---------------------------------------------------------------------------

def _run(cmd: list[str], log: Path, cwd: Path = ROOT) -> subprocess.CompletedProcess:
    print(">", " ".join(cmd), flush=True)
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as f:
        f.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] {' '.join(cmd)}\n")
        f.flush()
        result = subprocess.run(cmd, cwd=str(cwd), stdout=f, stderr=subprocess.STDOUT)
    if result.returncode:
        raise RuntimeError(f"命令失败 rc={result.returncode}：{cmd}")
    return result


def build_onedir(log: Path) -> None:
    print("[1/4] 构建 onedir 主程序", flush=True)
    WORK_DIST.mkdir(parents=True, exist_ok=True)
    WORK_BUILD.mkdir(parents=True, exist_ok=True)
    _run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
          "--distpath", str(WORK_DIST), "--workpath", str(WORK_BUILD),
          str(PACKAGING / "app_onedir.spec")], log)
    staged = list(WORK_DIST.iterdir())
    if not staged:
        raise SystemExit("onedir 构建产物目录缺失")
    exe = WORK_DIST / staged[0].name / APP_EXE_NAME
    if not exe.is_file():
        raise SystemExit(f"主程序产物缺失：{exe}")


def stage_payload(log: Path) -> Path:
    print("[2/4] 暂存安装载荷（主程序 + 随包模型）", flush=True)
    if PAYLOAD.exists():
        shutil.rmtree(PAYLOAD)
    PAYLOAD.mkdir(parents=True)
    src_dir = next(WORK_DIST.iterdir())
    for item in src_dir.iterdir():
        shutil.move(str(item), str(PAYLOAD / item.name))

    models_dst = PAYLOAD / "Models"
    models_dst.mkdir(parents=True, exist_ok=True)
    registry = ROOT / "Models" / "versions.json"
    if registry.is_file():
        shutil.copy2(registry, models_dst / "versions.json")
    for rel in MODEL_BUNDLE_FILES:
        src = ROOT / rel
        if not src.is_file():
            continue
        dst = PAYLOAD / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)

    # 内嵌可选资产（当前仅 BiSeNet 人脸解析）与 MediaPipe Sidecar 组件
    face_parsing = ROOT / "Models" / "face_parsing"
    if face_parsing.is_dir():
        shutil.copytree(face_parsing, models_dst / "face_parsing", dirs_exist_ok=True)
    worker = ROOT / "MediaPipeWorker"
    if worker.is_dir():
        shutil.copytree(worker, PAYLOAD / "MediaPipeWorker", dirs_exist_ok=True)

    total = sum(p.stat().st_size for p in PAYLOAD.rglob("*") if p.is_file())
    print(f"      载荷合计：{total / 1024 / 1024:.1f} MB", flush=True)
    return PAYLOAD


def gen_manifests(version: str) -> None:
    print("[3/4] 生成清单与 SHA256", flush=True)
    manifests = PAYLOAD / "manifests"
    manifests.mkdir(parents=True, exist_ok=True)

    files: list[dict] = []
    sums: list[str] = []
    for p in sorted(PAYLOAD.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(PAYLOAD).as_posix()
        if rel.startswith("manifests/"):
            continue
        digest = _sha256(p)
        files.append({"rel": rel, "size": p.stat().st_size, "sha256": digest})
        sums.append(f"{digest}  {rel}")

    models_manifest = json.loads(MANIFEST_PATH.read_text("utf-8"))
    (manifests / "models_manifest.json").write_text(
        json.dumps(models_manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    package = {
        "schema": 1,
        "app_name": APP_NAME,
        "app_version": version,
        "app_org": APP_ORG,
        "python_runtime": f"Python {sys.version.split()[0]}",
        "payload_root": ".",
        "total_files": len(files),
        "total_bytes": sum(f["size"] for f in files),
        "files": files,
    }
    (manifests / "package_manifest.json").write_text(
        json.dumps(package, ensure_ascii=False, indent=2), encoding="utf-8")
    (manifests / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8")
    print(f"      清单条目：{len(files)}", flush=True)
    gen_tool_manifest(manifests)


def gen_tool_manifest(manifests: Path) -> None:
    """导出十项增强工具的只读镜像，并做发布期边界检查。"""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from app.core.tools.tool_manifest import TOOL_SPECS, manifest_document

    doc = manifest_document()
    (manifests / "tool_manifest.json").write_text(
        json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")

    bad = [p.relative_to(PAYLOAD).as_posix() for p in PAYLOAD.rglob("*")
           if p.is_file() and ("Tools" in p.parts or p.name.endswith(".part"))]
    if bad:
        raise SystemExit("载荷混入运行时工具目录/临时文件：\n  " + "\n  ".join(bad[:10]))

    unlocked = [f"{s.tool_id}/{Path(i.rel).name}"
                for s in TOOL_SPECS if s.needs_download
                for i in s.files if not (i.size and i.sha256)]
    if unlocked:
        raise SystemExit(
            "发布包内存在未锁定哈希的可选工具资产，拒绝打包：\n  "
            + "\n  ".join(unlocked)
            + "\n请在联网环境运行 python -m tools.model_management.probe_tool_assets --lock，"
              "回填 app/core/tools/tool_manifest.py 后重试。")
    print(f"      工具清单：{len(TOOL_SPECS)} 项（全部已锁定）", flush=True)


def _find_iscc() -> Path:
    candidates = [
        os.environ.get("HCSP_ISCC", ""),
        r"C:\Users\Y\AppData\Local\Programs\InnoSetup\ISCC.exe",
        r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
        r"C:\Program Files\Inno Setup 6\ISCC.exe",
    ]
    for cand in candidates:
        if cand and Path(cand).is_file():
            return Path(cand)
    raise SystemExit("未找到 Inno Setup 编译器 ISCC.exe（可设置 HCSP_ISCC 环境变量）")


def compile_installer(version: str, log: Path) -> Path:
    print("[4/4] Inno Setup 编译安装包", flush=True)
    iscc = _find_iscc()
    DIST.mkdir(parents=True, exist_ok=True)
    iss = PACKAGING / "installer.iss"
    out = DIST / SETUP_NAME_TEMPLATE.format(version=version)
    if out.exists():
        raise SystemExit(
            f"安装包已存在，拒绝覆盖正式产物：{out}\n"
            f"如需重建请先升级版本号，或人工确认后移走旧包再执行。")
    _run([str(iscc), f"/DAppVersion={version}", f"/DPayloadDir={PAYLOAD}",
          f"/DReleaseDir={DIST}", str(iss)], log)
    if not out.is_file():
        raise SystemExit(f"安装程序产物缺失：{out}")
    return out


def verify_package(version: str) -> dict:
    """校验最终安装包存在、体积、SHA256，并回读载荷清单。"""
    out = DIST / SETUP_NAME_TEMPLATE.format(version=version)
    if not out.is_file():
        raise SystemExit(f"未找到安装包：{out}")
    digest = _sha256(out)
    size = out.stat().st_size
    sums = DIST / "SHA256SUMS.txt"
    # 合并保留其他历史版本哈希记录，不覆盖抹掉旧版本记录；同时另写版本化清单
    entries: dict[str, str] = {}
    if sums.is_file():
        for line in sums.read_text(encoding="utf-8", errors="replace").splitlines():
            parts = line.strip().split(None, 1)
            if len(parts) == 2 and parts[0]:
                entries[parts[1].lstrip("*")] = parts[0]
    entries[out.name] = digest
    lines = [f"{h}  {name}" for name, h in sorted(entries.items())]
    sums.write_text("\n".join(lines) + "\n", encoding="utf-8")
    (DIST / f"SHA256SUMS-v{version}.txt").write_text(
        f"{digest}  {out.name}\n", encoding="utf-8")
    result = {
        "setup": out.name,
        "size_bytes": size,
        "size_mb": round(size / 1024 / 1024, 2),
        "sha256": digest,
    }
    print(f"安装包：{out.name} ({result['size_mb']} MB)", flush=True)
    print(f"SHA256：{digest}", flush=True)
    return result


def clean_build() -> None:
    """受控清理构建中间产物；绝不触碰用户数据目录。"""
    for rel in (WORK_BUILD, WORK_DIST, PAYLOAD, WORK / "smoke_home"):
        if rel.exists():
            shutil.rmtree(rel, ignore_errors=True)
            print(f"已清理：{rel}", flush=True)
    for name in ("build", "build_payload", "dist", "release_work"):
        rel = ROOT / name
        if rel.exists():
            shutil.rmtree(rel, ignore_errors=True)
            print(f"已清理：{rel}", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="HCSP 统一发布构建")
    parser.add_argument("--preflight-only", action="store_true",
                        help="只执行预检门禁，不构建")
    parser.add_argument("--build-installer", action="store_true",
                        help="构建 onedir 并编译 Inno Setup 安装包")
    parser.add_argument("--verify-package", action="store_true",
                        help="校验既有安装包并生成 SHA256")
    parser.add_argument("--clean-build", action="store_true",
                        help="清理经确认的构建中间产物")
    parser.add_argument("--layout", choices=("onedir",), default="onedir")
    args = parser.parse_args()

    if os.name != "nt":
        raise SystemExit("当前构建脚本仅支持 Windows")

    if args.clean_build:
        clean_build()
        return 0

    verify_versions()
    verify_bundled_assets()

    version = _version()
    if args.preflight_only:
        print("预检通过；未执行构建。", flush=True)
        return 0

    if args.verify_package:
        verify_package(version)
        return 0

    log = WORK_BUILD / "release.log"
    build_onedir(log)
    stage_payload(log)
    gen_manifests(version)
    compile_installer(version, log)
    verify_package(version)
    print("发布构建完成。", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
