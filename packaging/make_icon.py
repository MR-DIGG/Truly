"""Draws packaging/assets/truly.ico: the dashboard's mark (navy tile, a line, a gold dot) at icon sizes.

    python packaging/make_icon.py      (needs Pillow; only for changing the icon, not for building)
"""
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent / "assets"


def tile(size: int) -> Image.Image:
    s = 4  # draw big, then shrink, for smooth edges
    n = size * s
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    u = n / 32  # the favicon's 32x32 grid
    d.rounded_rectangle([0, 0, n - 1, n - 1], radius=6 * u, fill="#1A2232")
    d.line([5 * u, 16 * u, 27 * u, 16 * u], fill="#E8E2D4", width=max(1, round(2 * u)))
    d.ellipse([15 * u, 11 * u, 25 * u, 21 * u], fill="#CFA046")
    return img.resize((size, size), Image.LANCZOS)


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    big = tile(256)
    big.save(OUT / "truly.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    big.save(OUT / "truly.png")
    print("wrote", OUT / "truly.ico")
