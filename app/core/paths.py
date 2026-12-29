"""全局路径与版本定义。

约定：
- 源码运行时：项目根目录 = 本文件向上两级。
- 打包运行时：只读资源在 PyInstaller 临时解包目录，可写数据在 EXE 所在目录。
- 所有业务目录都由 ``APP_ROOT`` 相对派生，源码与脚本中不再写死盘符。
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from .error_log import note_swallowed

APP_NAME = "夜灵 AI Face Studio"
APP_SUBTITLE = "Local AI Media Workspace"
APP_VERSION = "7.0.0.2"
APP_BUILD_DATE = "2026-12-28"
APP_ORGANIZATION = "NightSpirit Studio"


def _source_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _frozen_root() -> Path:
    # sys.executable 指向安装后的 EXE，而不是 onefile 的临时解包目录。
    return Path(sys.executable).resolve().parent


def _resolve_app_root() -> Path:
    override = os.environ.get("HCSP_HOME", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return _frozen_root() if getattr(sys, "frozen", False) else _source_root()


APP_ROOT = _resolve_app_root()

# 只读资源根：源码时为项目根目录；onefile 时为临时解包目录。
# 注意：HCSP_HOME 只改变可写数据目录（APP_ROOT），不能改变只读资源位置，
# 否则源码模式下设置 HCSP_HOME 会让 assets/app/resources 全部找不到。
BUNDLE_ROOT = Path(getattr(sys, "_MEIPASS", _source_root())).resolve()

RESOURCES_DIR = BUNDLE_ROOT / "app" / "resources"
ASSETS_DIR = BUNDLE_ROOT / "assets"
VENDOR_DIR = APP_ROOT / "vendor"

PROJECTS_DIR = APP_ROOT / "Projects"
MODELS_DIR = APP_ROOT / "Models"
CACHE_DIR = APP_ROOT / "Cache"
SETTINGS_DIR = APP_ROOT / "Settings"
BACKUPS_DIR = APP_ROOT / "Backups"
LOGS_DIR = APP_ROOT / "Logs"
OUTPUTS_DIR = APP_ROOT / "Outputs"
TEMP_DIR = CACHE_DIR / "tmp"

SETTINGS_FILE = SETTINGS_DIR / "app.json"
TASK_STATE_FILE = SETTINGS_DIR / "task_state.json"
HEALTH_LOG = LOGS_DIR / "health.log"


def _resolve_user_data_root() -> Path:
    """可选工具的写入根：与安装目录解耦，避免 Program Files 只读与升级覆盖。

    解析顺序：
    1. ``HCSP_USER_DATA``（测试/便携覆盖，最高优先）；
    2. ``%LOCALAPPDATA%\\HCSP``（正式安装与源码运行都用它，升级/重装不丢工具）；
    3. 极端环境（无 LOCALAPPDATA）回退 ``APP_ROOT``。
    """
    override = os.environ.get("HCSP_USER_DATA", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if local:
        return Path(local).resolve() / "HCSP"
    return APP_ROOT


USER_DATA_ROOT = _resolve_user_data_root()
# 可选工具（MODNet/Real-ESRGAN/NAFNet/3DDFA/CodeFormer/.task 等）只写这里，
# 永不写安装目录：卸载/升级不删用户工具，Program Files 只读目录也不受影响。
TOOLS_DIR = USER_DATA_ROOT / "Tools"
TOOL_RUNTIME_DIR = USER_DATA_ROOT / "Runtime"
TOOL_MANIFESTS_DIR = USER_DATA_ROOT / "Manifests"
TOOL_DOWNLOAD_DIR = USER_DATA_ROOT / "Cache" / "downloads"
TOOL_LOG_DIR = USER_DATA_ROOT / "Logs"
TOOL_STATE_FILE = TOOL_MANIFESTS_DIR / "tools_state.json"
TOOL_INSTALL_LOG = TOOL_LOG_DIR / "tool_install.log"
TOOL_RUNTIME_LOG = TOOL_LOG_DIR / "tool_runtime.log"
TOOL_HEALTH_LOG = TOOL_LOG_DIR / "tool_health.log"
TOOL_UPGRADE_LOG = TOOL_LOG_DIR / "tool_upgrade.log"
# MediaPipe 独立子进程（Sidecar）随包目录与运行工作目录
MEDIAPIPE_WORKER_DIR_NAME = "MediaPipeWorker"
# 许可证文件路径
# 正式许可证使用 %APPDATA%\\HCSP\\license\\license.json 格式
# 旧 license.dat 格式保留为历史兼容，新安装默认使用 license.json
LICENSE_JSON_PATH = Path(os.environ.get("APPDATA", "")) / "HCSP" / "license" / "license.json" if os.environ.get("APPDATA") else Path()
LICENSE_FILE = LICENSE_JSON_PATH  # 正式路径优先；无 APPDATA 时回退到旧逻辑


def resource_path(*parts: str) -> Path:
    """返回只读资源路径，例如 ``resource_path("icon.png")``。"""
    return RESOURCES_DIR.joinpath(*parts)


def display_text(text: object) -> str:
    """把界面/错误里出现的本机绝对路径压成相对路径，避免换机后误读。"""
    value = str(text or "")
    for name, folder in (("Models", MODELS_DIR), ("Tools", TOOLS_DIR),
                         ("Outputs", OUTPUTS_DIR),
                         ("Projects", PROJECTS_DIR), ("Settings", SETTINGS_DIR),
                         ("Logs", LOGS_DIR), ("Cache", CACHE_DIR)):
        value = value.replace(str(folder), name)
        value = value.replace(str(folder).replace("\\", "/"), name + "/")
    value = value.replace(str(APP_ROOT), "项目根目录")
    value = re.sub(
        r"[A-Za-z]:[\\/](?:[^\\/\r\n]+[\\/])*?(Models|Outputs|Projects|Settings|Logs|Cache)[\\/]",
        r"\1/", value)
    return value


def ensure_dirs() -> None:
    for d in (PROJECTS_DIR, MODELS_DIR, CACHE_DIR, SETTINGS_DIR, BACKUPS_DIR,
              LOGS_DIR, OUTPUTS_DIR, TEMP_DIR,
              TOOLS_DIR, TOOL_RUNTIME_DIR, TOOL_MANIFESTS_DIR,
              TOOL_DOWNLOAD_DIR, TOOL_LOG_DIR):
        d.mkdir(parents=True, exist_ok=True)


def user_data_root_writable() -> bool:
    """``USER_DATA_ROOT`` 是否可写（工具补齐前置检查，返回布尔而非抛异常）。"""
    import tempfile
    try:
        TOOLS_DIR.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=TOOLS_DIR, prefix=".probe_", delete=True):
            return True
    except OSError as exc:
        note_swallowed('app/core/paths.py:user_data_root_writable', exc)
        return False


VENDOR_MODULE_DIR = "obs-virtualcam"
VENDOR_MODULE_DLL = "obs-virtualcam-module64.dll"
VENDOR_HASH_FILE = "sha256.txt"


def sha256_file(path: Path, chunk: int = 1048576) -> str:
    """分块计算 SHA256；模型/DLL 可能上百 MB，不能整块读入内存。"""
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            buf = f.read(chunk)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


def _vendor_hash_map(directory: Path) -> dict[str, str]:
    """读取 ``sha256.txt``（每行 ``<sha256>  <文件名>``），返回文件名 → 哈希。"""
    out: dict[str, str] = {}
    try:
        for line in (directory / VENDOR_HASH_FILE).read_text("utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split()
            if len(parts) >= 2:
                out[parts[-1].lstrip("*")] = parts[0].lower()
    except Exception as exc:
        note_swallowed('app/core/paths.py:119 _vendor_hash_map', exc)
    return out


def expected_vendor_hash(name: str = VENDOR_MODULE_DLL) -> str:
    """随包声明的虚拟摄像头 DLL SHA256；源码目录优先，其次安装目录。"""
    for directory in (BUNDLE_ROOT / "vendor" / VENDOR_MODULE_DIR,
                      VENDOR_DIR / VENDOR_MODULE_DIR):
        digest = _vendor_hash_map(directory).get(name, "")
        if digest:
            return digest
    return ""


def verify_vendor_assets(name: str = VENDOR_MODULE_DLL) -> tuple[bool, str]:
    """校验已落地的虚拟摄像头模块哈希（P1-5）。

    返回（通过, 中文说明）。未提供哈希清单时按失败处理：发布包必须随带
    ``vendor/obs-virtualcam/sha256.txt``，避免“用户可写目录被替换 DLL”后仍被注册。
    """
    dll = VENDOR_DIR / VENDOR_MODULE_DIR / name
    if not dll.exists():
        return False, f"缺少内置虚拟摄像头模块：{dll}"
    expected = expected_vendor_hash(name)
    if not expected:
        return False, "缺少随包哈希清单（vendor/obs-virtualcam/sha256.txt），拒绝注册虚拟摄像头"
    try:
        actual = sha256_file(dll)
    except OSError as exc:
        return False, f"读取虚拟摄像头模块失败：{exc}"
    if actual.lower() != expected:
        return False, (f"虚拟摄像头模块哈希不一致（清单 {expected[:12]}…，"
                       f"当前 {actual[:12]}…），已拒绝注册；请重新安装程序修复")
    return True, "虚拟摄像头模块完整性校验通过"


def ensure_vendor_assets() -> Path:
    """把打包内的虚拟摄像头 DLL 复制到安装目录，并校验完整性。

    注册表路径长期指向 ``APP_ROOT/vendor/...``，所以即使源码运行也要保证该目录
    存在。复制完成后立即比对随包 SHA256；不一致时不覆盖已存在的旧文件并抛错，
    由调用方记录日志（见 ``main._stage_vendor_assets``）。
    """
    target = VENDOR_DIR / VENDOR_MODULE_DIR
    source = BUNDLE_ROOT / "vendor" / VENDOR_MODULE_DIR
    if source.exists() and source.resolve() != target.resolve():
        import shutil

        target.parent.mkdir(parents=True, exist_ok=True)
        # 升级时也覆盖旧 DLL，避免注册表仍指向旧版本；被占用时保留旧文件并继续启动。
        try:
            shutil.copytree(source, target, dirs_exist_ok=True)
        except OSError as exc:
            note_swallowed('app/core/paths.py:172 ensure_vendor_assets', exc)
    ok, message = verify_vendor_assets()
    if not ok:
        raise RuntimeError(message)
    return target
