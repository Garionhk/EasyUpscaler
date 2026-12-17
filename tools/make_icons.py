"""Build the EasyUpscaler icon pack.

    python tools/make_icons.py [path/to/EasyAI-1024.png]

The EasyAI family look: the orange tile with the cream star mascot, and the
app name in white at the bottom (like EasyMUseV and EasyMiniDirector). For
EasyUpscaler the star itself shows the idea: its left half is blocky low-resolution
pixels, the right half is smooth, split by a divider like the app's
before/after compare view.

Large sizes carry the "EasyUpscaler" label; the taskbar sizes (32 px and below)
leave it out, because text that small is only a smudge.

Writes assets/icons/EasyUpscaler.ico (all Windows sizes), EasyUpscaler-{16,32,48,256,1024}.png
and EasyUpscaler-Icon.png (the 1024 master).
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from scipy import ndimage

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SOURCE = Path(r"D:\Programming\EasyAI\assets\icons\EasyAI-1024.png")
OUT = ROOT / "assets" / "icons"

ICO_SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
SHARPEN_BELOW = 48
TEXT_FROM = 40            # sizes from here up carry the label

S = 1024                  # master size


def _cream_mask(img: np.ndarray) -> np.ndarray:
    """Soft mask (0..1) of the cream star, eyes and mouth included."""
    r, g, b = img[..., 0] / 255, img[..., 1] / 255, img[..., 2] / 255
    # Cream is bright with little red/blue difference; the tile is saturated orange.
    cream = np.clip(((b - 0.45) / 0.25), 0, 1)
    hard = ndimage.binary_fill_holes(cream > 0.5)
    hard = ndimage.binary_opening(hard, iterations=2)
    # Keep only the biggest blob: the star.
    lab, n = ndimage.label(hard)
    if n > 1:
        sizes = ndimage.sum(hard, lab, range(1, n + 1))
        hard = lab == (1 + int(np.argmax(sizes)))
    soft = np.where(hard, 1.0, 0.0)
    edge = ndimage.binary_dilation(hard, iterations=3) & ~ndimage.binary_erosion(hard, iterations=3)
    soft[edge] = cream[edge]
    return np.clip(soft, 0, 1)


def _tile(src: Image.Image) -> Image.Image:
    """The orange rounded tile, rebuilt without the star (gradient from the source)."""
    a = np.asarray(src).astype(np.float32)
    top = a[60:120, 300:700, :3].reshape(-1, 3).mean(0)
    bottom = a[S - 120:S - 60, 300:700, :3].reshape(-1, 3).mean(0)
    left = a[300:700, 60:120, :3].reshape(-1, 3).mean(0)
    right = a[300:700, S - 120:S - 60, :3].reshape(-1, 3).mean(0)
    yy, xx = np.mgrid[0:S, 0:S].astype(np.float32) / (S - 1)
    rgb = (top * (1 - yy)[..., None] + bottom * yy[..., None]) * 0.5 \
        + (left * (1 - xx)[..., None] + right * xx[..., None]) * 0.5
    alpha = np.asarray(src)[..., 3]
    out = np.dstack([np.clip(rgb, 0, 255).astype(np.uint8), alpha])
    return Image.fromarray(out, "RGBA")


def _star(src: Image.Image) -> Image.Image:
    a = np.asarray(src)
    m = _cream_mask(a.astype(np.float32))
    star = a.copy()
    star[..., 3] = (m * 255).astype(np.uint8)
    box = Image.fromarray(star, "RGBA").getbbox()
    return Image.fromarray(star, "RGBA").crop(box)


def _pixel_split(star: Image.Image, block: int) -> Image.Image:
    """Left half blocky, right half smooth, with a divider line."""
    w, h = star.size
    small = star.resize((max(1, w // block), max(1, h // block)), Image.BOX)
    blocky = small.resize((w, h), Image.NEAREST)
    # Pre-multiplied look: hard-edged alpha for the blocky half.
    ba = np.asarray(blocky).copy()
    ba[..., 3] = np.where(ba[..., 3] > 128, 255, 0)
    blocky = Image.fromarray(ba, "RGBA")
    split = int(w * 0.5)
    out = star.copy()
    out.paste(blocky.crop((0, 0, split, h)), (0, 0))
    return out, split


def _font(px: int) -> ImageFont.FreeTypeFont:
    for name in ("seguibl.ttf", "segoeuib.ttf", "arialbd.ttf"):
        try:
            return ImageFont.truetype(name, px)
        except OSError:
            continue
    return ImageFont.load_default()


def build(src: Image.Image, with_text: bool) -> Image.Image:
    canvas = _tile(src)
    star = _star(src)
    scale = 0.74 if with_text else 0.86
    sw = int(S * 0.70) if not with_text else int(S * 0.56)
    sh = int(star.height * sw / star.width)
    star = star.resize((sw, sh), Image.LANCZOS)
    block = max(6, sw // 16)
    star, split = _pixel_split(star, block)
    x = (S - sw) // 2
    y = int(S * 0.115)
    if not with_text:
        y = (S - sh) // 2 + int(S * 0.01)

    # Soft drop shadow, like the family icons' depth.
    shadow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    sa = np.asarray(star)[..., 3]
    sh_img = Image.fromarray(np.dstack([np.full_like(sa, 120), np.full_like(sa, 40),
                                        np.zeros_like(sa), (sa * 0.35).astype(np.uint8)]), "RGBA")
    shadow.paste(sh_img, (x, y + int(S * 0.015)), sh_img)
    canvas = Image.alpha_composite(canvas, shadow.filter(ImageFilter.GaussianBlur(S * 0.012)))
    layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    layer.paste(star, (x, y), star)
    canvas = Image.alpha_composite(canvas, layer)

    # The compare divider through the star, with a round handle.
    d = ImageDraw.Draw(canvas)
    lx = x + split
    lw = max(6, S // 95)
    top, bot = y - int(S * 0.03), y + sh + int(S * 0.01)
    d.rounded_rectangle((lx - lw // 2, top, lx + lw // 2, bot), radius=lw // 2,
                        fill=(255, 255, 255, 255))
    r = int(S * 0.05)
    cy = y + int(sh * 0.80)
    d.ellipse((lx - r, cy - r, lx + r, cy + r), fill=(255, 255, 255, 255))
    # Little arrows on the handle: ◀ ▶
    a = int(r * 0.45)
    orange = (238, 98, 22, 255)
    d.polygon([(lx - a * 0.25, cy - a), (lx - a * 0.25, cy + a), (lx - a * 1.25, cy)], fill=orange)
    d.polygon([(lx + a * 0.25, cy - a), (lx + a * 0.25, cy + a), (lx + a * 1.25, cy)], fill=orange)

    if with_text:
        text = "EasyUpscaler"
        # Shrink until the name fits inside the tile with a margin: twelve
        # letters do not fit at the size the old seven-letter name used.
        px = int(S * 0.165)
        font = _font(px)
        while d.textlength(text, font=font) > S * 0.84 and px > 20:
            px -= 4
            font = _font(px)
        tb = d.textbbox((0, 0), text, font=font)
        tw, th = tb[2] - tb[0], tb[3] - tb[1]
        tx = (S - tw) // 2 - tb[0]
        ty = int(S * 0.905) - th - tb[1]
        d.text((tx + 4, ty + 6), text, font=font, fill=(150, 50, 0, 90))
        d.text((tx, ty), text, font=font, fill=(255, 255, 255, 255))

    # Keep the source tile's rounded-corner alpha.
    alpha = np.minimum(np.asarray(canvas)[..., 3], np.asarray(src)[..., 3])
    out = np.asarray(canvas).copy()
    out[..., 3] = alpha
    return Image.fromarray(out, "RGBA")


def resized(image: Image.Image, size: int) -> Image.Image:
    out = image.resize((size, size), Image.LANCZOS)
    if size < SHARPEN_BELOW:
        out = out.filter(ImageFilter.UnsharpMask(radius=0.6, percent=90, threshold=0))
    return out


def main() -> int:
    src_path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_SOURCE
    src = Image.open(src_path).convert("RGBA").resize((S, S), Image.LANCZOS)
    big = build(src, with_text=True)
    small = build(src, with_text=False)
    OUT.mkdir(parents=True, exist_ok=True)
    big.save(OUT / "EasyUpscaler-1024.png")
    big.save(ROOT / "EasyUpscaler-Icon.png")
    frames = [resized(big if s >= TEXT_FROM else small, s) for s in ICO_SIZES]
    ico = OUT / "EasyUpscaler.ico"
    frames[-1].save(ico, format="ICO", sizes=[(s, s) for s in ICO_SIZES],
                    append_images=frames[:-1])
    for s, f in zip(ICO_SIZES, frames):
        if s in (16, 32, 48, 256):
            f.save(OUT / f"EasyUpscaler-{s}.png")
    print(f"wrote {ico} ({ico.stat().st_size // 1024} KB) and PNGs")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
