"""由 assets/brand/yl.jpg 生成窗口图标和多尺寸 Windows ICO。"""
from __future__ import annotations

from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "assets" / "brand" / "yl.jpg"
RES = ROOT / "app" / "resources"
PACKAGING = ROOT / "packaging"
SIZES = (16, 24, 32, 48, 64, 128, 256)


def main() -> None:
    if not SOURCE.exists():
        raise SystemExit(f"缺少图标源文件：{SOURCE.relative_to(ROOT)}")
    RES.mkdir(parents=True, exist_ok=True)
    PACKAGING.mkdir(parents=True, exist_ok=True)
    image = Image.open(SOURCE).convert("RGBA")
    side = min(image.size)
    image = image.crop(((image.width - side) // 2, (image.height - side) // 2,
                        (image.width + side) // 2, (image.height + side) // 2))
    for size, name in ((512, "icon.png"), (256, "icon_256.png"), (64, "icon_64.png")):
        image.resize((size, size), Image.Resampling.LANCZOS).save(
            RES / name, format="PNG", optimize=True)
    image.resize((256, 256), Image.Resampling.LANCZOS).save(
        PACKAGING / "yl.ico", format="ICO", sizes=[(s, s) for s in SIZES])
    print("生成：app/resources/icon.png、packaging/yl.ico")


if __name__ == "__main__":
    main()
