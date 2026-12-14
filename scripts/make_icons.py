"""Generate LiveSub-Hub icon assets with Pillow (offline, no network).

Produces:
* ``assets/app_icon.ico``        multi-size Windows icon (tray + window + exe)
* ``app/server/static/icons/``   192/512 PWA + apple-touch icons
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[1]

BG = (16, 20, 27)
BG_EDGE = (8, 10, 14)
BAR_SRC = (77, 163, 255)
BAR_DST = (240, 246, 255)
LIVE = (255, 93, 93)
MUTED = (120, 140, 162)


def draw(size: int) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    pad = max(2, size // 32)
    radius = size // 5
    body = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw_body = ImageDraw.Draw(body)
    draw_body.rounded_rectangle(
        [pad, pad, size - pad, size - pad],
        radius=radius,
        fill=BG,
    )
    # soft top highlight for depth
    glow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    g = ImageDraw.Draw(glow)
    g.rounded_rectangle(
        [pad, pad, size - pad, size // 2], radius=radius, fill=(255, 255, 255, 14)
    )
    glow = glow.filter(ImageFilter.GaussianBlur(size / 40))
    img.alpha_composite(body)
    img.alpha_composite(glow)

    d = ImageDraw.Draw(img)
    unit = size / 64.0
    left = 13 * unit
    right = 51 * unit
    bar_h = 5.5 * unit
    gap = 8 * unit

    def bar(y: float, width_frac: float, color, outline=False) -> None:
        w = (right - left) * width_frac
        r = bar_h / 2
        d.rounded_rectangle([left, y, left + w, y + bar_h], radius=r, fill=color)
        if outline:
            d.rounded_rectangle(
                [left, y, left + w, y + bar_h], radius=r,
                outline=(*MUTED, 200), width=max(1, int(unit)),
            )

    top = 17 * unit
    bar(top + 0 * gap, 0.78, BAR_SRC)
    bar(top + 1 * gap, 0.55, BAR_DST)
    bar(top + 2 * gap, 0.30, (*MUTED, 255), outline=True)

    # live dot
    dot_r = 4.2 * unit
    cx, cy = size - 15 * unit, 14 * unit
    d.ellipse([cx - dot_r, cy - dot_r, cx + dot_r, cy + dot_r], fill=LIVE)
    d.ellipse([cx - dot_r, cy - dot_r, cx + dot_r, cy + dot_r],
              outline=(255, 255, 255, 90), width=max(1, int(unit)))
    return img


def main() -> int:
    assets = ROOT / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    icons_dir = ROOT / "app" / "server" / "static" / "icons"
    icons_dir.mkdir(parents=True, exist_ok=True)

    master = draw(512)
    ico_sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    master.save(assets / "app_icon.ico", format="ICO", sizes=ico_sizes)
    print(f"wrote {assets / 'app_icon.ico'}")

    master.resize((512, 512), Image.LANCZOS).save(icons_dir / "icon-512.png")
    master.resize((192, 192), Image.LANCZOS).save(icons_dir / "icon-192.png")
    master.resize((180, 180), Image.LANCZOS).save(icons_dir / "apple-touch-icon.png")
    print(f"wrote PWA icons into {icons_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
