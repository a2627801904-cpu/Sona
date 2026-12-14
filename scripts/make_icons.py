"""Generate 声映 Sona icon assets offline (Pillow + NumPy).

Produces a cohesive Apple-craft squircle icon system:
* ``assets/app_icon.ico``                  multi-size Windows icon (16..256, optically tuned <=32px)
* ``app/server/static/icons/icon-512.png`` PWA 512px maskable/any icon
* ``app/server/static/icons/icon-192.png`` PWA 192px icon
* ``app/server/static/icons/apple-touch-icon.png`` iOS 180px opaque home-screen icon
* ``app/server/static/icons/favicon-32.png`` & ``favicon.ico`` crisp browser tab favicons
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[1]


def _squircle_mask(size: int, margin: float, power: float = 4.6) -> Image.Image:
    """Render an anti-aliased Apple-style continuous superellipse mask."""
    coords = np.linspace(-1.0, 1.0, size, dtype=np.float32)
    yy, xx = np.meshgrid(coords, coords, indexing="ij")
    scale = 1.0 - (2.0 * margin / float(size))
    nx = np.abs(xx) / max(0.1, scale)
    ny = np.abs(yy) / max(0.1, scale)
    dist = np.power(np.power(nx, power) + np.power(ny, power), 1.0 / power)
    # 1.25px soft anti-aliased edge feather
    aa = 1.6 / float(size)
    alpha = np.clip((1.0 - dist) / aa + 0.5, 0.0, 1.0)
    return Image.fromarray((alpha * 255.0).astype(np.uint8), mode="L")


def _chassis_layer(size: int, margin: float, full_bleed: bool = False) -> Image.Image:
    """Deep obsidian smoked-glass body with subtle top ambient light & blue aura."""
    y = np.linspace(0.0, 1.0, size, dtype=np.float32)[:, None]
    x = np.linspace(0.0, 1.0, size, dtype=np.float32)[None, :]

    # Subtle obsidian gradient: #1D2028 top -> #0A0B0F bottom
    r = 29.0 * (1.0 - y) + 10.0 * y
    g = 32.0 * (1.0 - y) + 11.0 * y
    b = 40.0 * (1.0 - y) + 15.0 * y

    # Soft Apple-blue optical luminescence behind the upper acoustic triad
    dx = (x - 0.50) / 0.34
    dy = (y - 0.35) / 0.28
    aura = np.exp(-0.5 * (dx * dx + dy * dy))
    r = np.clip(r + 12.0 * aura, 0, 255)
    g = np.clip(g + 46.0 * aura, 0, 255)
    b = np.clip(b + 96.0 * aura, 0, 255)

    # Top specular sheen (very restrained)
    sheen = np.clip(1.0 - y * 2.4, 0.0, 1.0) ** 2 * 14.0
    r = np.clip(r + sheen, 0, 255)
    g = np.clip(g + sheen, 0, 255)
    b = np.clip(b + sheen * 1.1, 0, 255)

    a = np.full((size, size), 255, dtype=np.uint8)
    rgba = np.dstack([r.astype(np.uint8), g.astype(np.uint8), b.astype(np.uint8), a])
    img = Image.fromarray(rgba, mode="RGBA")

    if not full_bleed:
        mask = _squircle_mask(size, margin)
        # Subtle concentric specular rim along the squircle perimeter
        inner_mask = _squircle_mask(size, margin + max(1.5, size * 0.012))
        rim_arr = np.clip(
            np.asarray(mask, dtype=np.int16) - np.asarray(inner_mask, dtype=np.int16),
            0,
            255,
        ).astype(np.float32)
        # Top half catches slightly brighter glass reflection than bottom
        rim_weight = (0.30 * (1.0 - y) + 0.08 * y)
        rim_alpha = np.clip(rim_arr * rim_weight, 0, 255).astype(np.uint8)
        rim_rgba = np.zeros((size, size, 4), dtype=np.uint8)
        rim_rgba[..., 0:3] = 255
        rim_rgba[..., 3] = rim_alpha

        img.putalpha(mask)
        img = Image.alpha_composite(img, Image.fromarray(rim_rgba, mode="RGBA"))
    return img


def _draw_gradient_pill(
    canvas: Image.Image,
    box: tuple[float, float, float, float],
    top_rgb: tuple[int, int, int],
    bot_rgb: tuple[int, int, int],
    alpha: int = 255,
) -> None:
    """Draw a vertically shaded capsule/pill onto canvas."""
    x0, y0, x1, y1 = box
    w = max(2, int(round(x1 - x0)))
    h = max(2, int(round(y1 - y0)))
    rad = min(w, h) / 2.0

    t = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    grad = np.zeros((h, w, 4), dtype=np.uint8)
    for c in range(3):
        grad[..., c] = np.clip(top_rgb[c] * (1.0 - t) + bot_rgb[c] * t, 0, 255).astype(np.uint8)
    grad[..., 3] = alpha
    patch = Image.fromarray(grad, mode="RGBA")

    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w - 1, h - 1], radius=rad, fill=255)
    patch.putalpha(Image.fromarray(
        (np.asarray(mask, dtype=np.float32) * (alpha / 255.0)).astype(np.uint8), mode="L"
    ))
    canvas.alpha_composite(patch, (int(round(x0)), int(round(y0))))


def render_icon(target_size: int, *, compact: bool = False, full_bleed: bool = False) -> Image.Image:
    """Render 声映 Sona icon supersampled 4x for razor-sharp antialiasing."""
    scale = 4 if target_size <= 256 else 2
    size = target_size * scale
    margin = 0.0 if full_bleed else (size * (0.045 if compact else 0.068))
    img = _chassis_layer(size, margin, full_bleed=full_bleed)

    # Core glyph proportions (声 = 3 blue resonance bars, 映 = 2 luminous caption pills)
    cx = size * 0.50
    wave_cy = size * (0.37 if compact else 0.365)

    bar_w = size * (0.115 if compact else 0.088)
    bar_gap = size * (0.175 if compact else 0.148)
    heights = (
        (size * 0.21, size * 0.33, size * 0.21)
        if compact
        else (size * 0.195, size * 0.305, size * 0.195)
    )

    # Soft blue optical glow beneath the resonance bars (high-res icons)
    if not compact:
        glow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        gd = ImageDraw.Draw(glow)
        for idx, h in enumerate(heights):
            bx = cx + (idx - 1) * bar_gap
            gd.rounded_rectangle(
                [bx - bar_w * 0.7, wave_cy - h * 0.52, bx + bar_w * 0.7, wave_cy + h * 0.52],
                radius=bar_w * 0.7,
                fill=(10, 132, 255, 78),
            )
        glow = glow.filter(ImageFilter.GaussianBlur(size * 0.042))
        if not full_bleed:
            # Clip glow cleanly inside the squircle silhouette
            sq = _squircle_mask(size, margin)
            ga = np.minimum(np.asarray(glow.getchannel("A")), np.asarray(sq))
            glow.putalpha(Image.fromarray(ga, mode="L"))
        img = Image.alpha_composite(img, glow)

    # Draw 3 luminous Apple Blue -> Ice Cyan resonance bars
    for idx, h in enumerate(heights):
        bx = cx + (idx - 1) * bar_gap
        top_c = (118, 214, 255) if idx == 1 else (76, 188, 255)
        bot_c = (10, 132, 255) if idx == 1 else (0, 108, 232)
        _draw_gradient_pill(
            img,
            (bx - bar_w / 2.0, wave_cy - h / 2.0, bx + bar_w / 2.0, wave_cy + h / 2.0),
            top_c,
            bot_c,
            alpha=255,
        )

    # Draw 2 luminous subtitle bars (source frosted silver + dominant porcelain white)
    sub1_w = size * (0.50 if compact else 0.44)
    sub2_w = size * (0.72 if compact else 0.64)
    sub_h1 = size * (0.072 if compact else 0.056)
    sub_h2 = size * (0.095 if compact else 0.076)
    sub1_y = size * (0.615 if compact else 0.605)
    sub2_y = size * (0.740 if compact else 0.715)

    _draw_gradient_pill(
        img,
        (cx - sub1_w / 2.0, sub1_y - sub_h1 / 2.0, cx + sub1_w / 2.0, sub1_y + sub_h1 / 2.0),
        (235, 238, 248),
        (195, 202, 218),
        alpha=215 if compact else 185,
    )
    _draw_gradient_pill(
        img,
        (cx - sub2_w / 2.0, sub2_y - sub_h2 / 2.0, cx + sub2_w / 2.0, sub2_y + sub_h2 / 2.0),
        (255, 255, 255),
        (232, 236, 245),
        alpha=255,
    )

    return img.resize((target_size, target_size), Image.LANCZOS)


def main() -> int:
    assets = ROOT / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    icons_dir = ROOT / "app" / "server" / "static" / "icons"
    icons_dir.mkdir(parents=True, exist_ok=True)

    # Multi-resolution Windows ICO with optically bolded small sizes (16/24/32)
    ico_frames = [
        render_icon(256, compact=False),
        render_icon(128, compact=False),
        render_icon(64, compact=False),
        render_icon(48, compact=False),
        render_icon(32, compact=True),
        render_icon(24, compact=True),
        render_icon(16, compact=True),
    ]
    ico_frames[0].save(
        assets / "app_icon.ico",
        format="ICO",
        append_images=ico_frames[1:],
    )
    print(f"wrote {assets / 'app_icon.ico'}")

    # Web & PWA icons
    icon_512 = render_icon(512, compact=False)
    icon_512.save(icons_dir / "icon-512.png")
    render_icon(192, compact=False).save(icons_dir / "icon-192.png")
    # Apple iOS Home Screen icon expects opaque full-bleed square (iOS applies its own squircle mask)
    render_icon(180, compact=False, full_bleed=True).convert("RGB").save(
        icons_dir / "apple-touch-icon.png"
    )
    fav32 = render_icon(32, compact=True)
    fav16 = render_icon(16, compact=True)
    fav32.save(icons_dir / "favicon-32.png")
    fav32.save(icons_dir / "favicon.ico", format="ICO", append_images=[fav16])
    print(f"wrote Web/PWA icons into {icons_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
