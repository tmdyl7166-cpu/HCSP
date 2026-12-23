"""开发机构建脚本：把发布包需要的人脸模型下载到 Models 目录。

发布版不会调用本脚本，也不会在运行时下载模型：人脸检测 / 特征 / 换脸 /
修复模型由 ``packaging/build_release.py`` 随安装包内置。这里只在准备
构建机、或模型文件被误删时使用。

用法：
    python -m tools.fetch_models            # 只下必需的人脸定位模型（很小）
    python -m tools.fetch_models --all      # 连同换脸、人脸特征、人脸修复模型（约 1 GB）
    python -m tools.fetch_models --keys yunet,arcface,inswapper

模型受各自授权约束：insightface / inswapper / GFPGAN 均为“非商业研究用途”，
商用前请自行核查许可。程序只负责按你的确认下载，不代为授权。
"""
from __future__ import annotations

import argparse
import sys

from app.core import model_install, models
from app.core.paths import MODELS_DIR


def _print_progress(label: str, pct: float, done: float, total: float) -> None:
    print(f"\r  {label}：{pct:5.1f}%  {done:.0f}/{total:.0f} MB", end="", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="下载夜灵 AI Face Studio 所需模型")
    parser.add_argument("--all", action="store_true", help="下载换脸所需全部模型")
    parser.add_argument("--keys", default="", help="逗号分隔：yunet,arcface,inswapper,gfpgan")
    args = parser.parse_args()

    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    print(f"模型目录：{MODELS_DIR}")

    for name, (url, size) in model_install.OPENCV_FILES.items():
        dst = model_install.OPENCV_FACES / name
        if dst.is_file() and dst.stat().st_size >= int(size * 0.92):
            print(f"  {name}：已存在，跳过")
            continue
        print(f"  正在下载 {name}...")
        model_install.download(url, dst, size, "人脸检测", _print_progress)
        print()

    if args.all:
        for item in models.MODEL_ITEMS:
            if models.is_installed(item):
                print(f"  {item.name}：已存在（{models.size_mb(item)} MB），跳过")
                continue
            print(f"  正在下载 {item.name}（{item.expect / 1048576:.0f} MB）...")
            ok = model_install.download(item.url, item.path, item.expect, item.name, _print_progress)
            print()
            if ok:
                print(f"  {item.name}：完成")
    elif args.keys:
        for key in [k.strip() for k in args.keys.split(",") if k.strip()]:
            item = models.item_by_key(key)
            if item is None:
                print(f"  未知模型：{key}")
                continue
            if models.is_installed(item):
                print(f"  {item.name}：已存在，跳过")
                continue
            print(f"  正在下载 {item.name}...")
            model_install.download(item.url, item.path, item.expect, item.name, _print_progress)
            print()
    else:
        item = models.item_by_key("yunet")
        if item and not models.is_installed(item):
            model_install.download(item.url, item.path, item.expect, item.name, _print_progress)
            print()

    print()
    model_install.extract_emap(verbose=True)
    for row in models.inventory():
        mark = "已就绪" if row["ready"] else ("缺少（必需）" if row["required"] else "未安装（可选）")
        print(f"  {row['name']}：{mark}  {row['size_mb']} MB")

    if models.swap_stack_ready():
        print("\n换脸模型已齐全，构建安装包时会随包内置。")
    else:
        print("\n换脸模型还不齐全：请重新运行本脚本或检查 Models 目录；"
              "发布版用户无需下载，可直接重新运行安装程序修复。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
