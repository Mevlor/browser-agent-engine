"""生成托盘与快捷方式用的图标（assets/icon.ico）。"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "assets"


def draw_icon() -> Image.Image:
    image = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle([8, 8, 248, 248], radius=52, fill=(27, 38, 59))
    draw.rounded_rectangle([52, 60, 204, 188], radius=16, outline=(236, 239, 241), width=10)
    draw.line([52, 100, 204, 100], fill=(236, 239, 241), width=8)
    for x in (76, 116, 156):
        draw.ellipse([x, 74, x + 16, 90], fill=(144, 202, 249))
    draw.rounded_rectangle([76, 124, 180, 164], radius=8, outline=(144, 202, 249), width=8)
    draw.ellipse([168, 160, 232, 224], fill=(46, 125, 50), outline=(255, 255, 255), width=8)
    return image


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    icon = draw_icon()
    png = OUT / "icon.png"
    ico = OUT / "icon.ico"
    icon.save(png)
    icon.save(ico, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (256, 256)])
    print(f"已生成 {png} 与 {ico}")


if __name__ == "__main__":
    main()
