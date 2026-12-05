"""Draws packaging/assets/truly.ico (and truly-listening.ico, the tray icon while the mic is on: ADR-0023): the dashboard's mark in the Forest colours (ADR-0019):
a deep green tile, a cream line and a gold dot, at icon sizes.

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
    d.rounded_rectangle([0, 0, n - 1, n - 1], radius=6 * u, fill="#16211C",
                        outline="#2C4238", width=max(1, round(u)))
    d.line([5 * u, 16 * u, 27 * u, 16 * u], fill="#E3E8DF", width=max(1, round(3 * u)))
    d.ellipse([14 * u, 10 * u, 26 * u, 22 * u], fill="#D4B26A", outline="#16211C", width=max(1, round(2 * u)))
    return img.resize((size, size), Image.LANCZOS)


def listening(size: int) -> Image.Image:
    """The same tile with a red "mic on" dot in the top-right corner, big enough to see at 16 px."""
    img = tile(size).resize((size * 4, size * 4), Image.LANCZOS)
    d = ImageDraw.Draw(img)
    n = size * 4
    r = n * 0.25
    cx, cy = n - r - n * 0.02, r + n * 0.02
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill="#E5484D", outline="#FFFFFF", width=max(1, round(n / 40)))
    return img.resize((size, size), Image.LANCZOS)


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    big = tile(256)
    big.save(OUT / "truly.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    big.save(OUT / "truly.png")
    print("wrote", OUT / "truly.ico")
    sizes = [16, 24, 32, 48, 64, 128, 256]
    imgs = [listening(n) for n in sizes]
    imgs[-1].save(OUT / "truly-listening.ico", sizes=[(n, n) for n in sizes], append_images=imgs[:-1])
    print("wrote", OUT / "truly-listening.ico")
