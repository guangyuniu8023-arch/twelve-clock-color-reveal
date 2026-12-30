#!/usr/bin/env python3
"""Offline fixed-script renderer for `twelve-clock-color-reveal` (live · 十二格时钟复色).

Generates a 1280x720 (16:9) @ 30fps, 440 frames (14.67s) H.264 MP4 color-reveal collage:
  - Deep moody forest-green backdrop (#040b04).
  - Phase 1 (0.00-6.79s): Central full-color hero photo inside a double-stroked rounded frame,
    ringed by 12 grayscale clock-face thumbnails + italic handwritten letter column on the right
    (LaBelleAurore + NotoSansSC-Bold). A delicate dotted white clock hand sweeps clockwise across
    12 exact beats (0.16, 0.42, 0.75, 1.08, 1.42, 1.75, 2.42, 3.33, 4.00, 4.83, 5.67, 6.50s),
    switching each touched thumbnail smoothly from monochrome grayscale to vivid full color.
  - Phase 2 (6.79-8.66s): Cubic ease-in-out gather of all 12 frames converging tightly into the
    center inside an expanding double-stroked rounded frame -> crisp transition to fullscreen.
  - Phase 3 (8.66-14.67s): 7 dramatic fullscreen grayscale-to-color geometric mask reveal segments
    (cuts at 9.52, 10.42, 11.33, 12.16, 13.00, 13.83s): sliding square window, horizontal split
    expand, diagonal ribbon sweep, radial circle expand, iris contract, horizontal band reveal,
    and full bloom — each paired with smooth photo push-in.
  - Graceful 1..N photo support & clean silent MP4 (`-an`) when no BGM is provided.
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

try:
    import cv2  # type: ignore
except Exception:
    cv2 = None

CANVAS_W = 1280
CANVAS_H = 720
FPS = 30
TOTAL_FRAMES = 440  # 14.667s

BG_FOREST = (4, 11, 4)        # #040b04
FRAME_SLATE = (111, 145, 156) # #6f919c
FRAME_LIGHT = (214, 232, 238)

REVEAL_BEATS = [0.16, 0.42, 0.75, 1.08, 1.42, 1.75, 2.42, 3.33, 4.00, 4.83, 5.67, 6.50]
GATHER_START = 6.79
GATHER_DUR = 1.85
PHASE3_START = 8.66
PHASE3_CUTS = [8.66, 9.52, 10.42, 11.33, 12.16, 13.00, 13.83, TOTAL_FRAMES / FPS]

CLOCK_CX = 452.0
CLOCK_CY = 360.0
RING_RX = 224.0
RING_RY = 216.0

SKILL_ROOT = Path(__file__).resolve().parent.parent
FONTS_DIR = SKILL_ROOT / "assets" / "fonts"
FONT_SCRIPT = FONTS_DIR / "LaBelleAurore.ttf"
FONT_NOTO_SC = FONTS_DIR / "NotoSansSC-Bold.ttf"

VARIED_FOCUSES = [
    (0.50, 0.45),
    (0.42, 0.40),
    (0.58, 0.46),
    (0.48, 0.34),
    (0.55, 0.55),
    (0.40, 0.50),
    (0.60, 0.38),
    (0.50, 0.58),
    (0.45, 0.42),
    (0.56, 0.44),
    (0.44, 0.48),
    (0.52, 0.38),
    (0.48, 0.52),
]

DEFAULT_LETTER = (
    "Twelve quiet hours,\n"
    "held in monochrome\n"
    "until the clock hand\n"
    "touches each frame.\n"
    "One gentle beat,\n"
    "then another,\n"
    "and every memory\n"
    "returns to color."
)


class RenderError(Exception):
    def __init__(self, code: str, message: str, remedy: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.remedy = remedy
        self.details = details or {}


def emit_json(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def parse_hex_color(value: Any, fallback: tuple[int, int, int]) -> tuple[int, int, int]:
    if not isinstance(value, str):
        return fallback
    s = value.strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if len(s) != 6:
        return fallback
    try:
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    except ValueError:
        return fallback


def contains_cjk(text: str) -> bool:
    for ch in text:
        cp = ord(ch)
        if (
            0x4E00 <= cp <= 0x9FFF
            or 0x3400 <= cp <= 0x4DBF
            or 0x3000 <= cp <= 0x303F
            or 0xFF00 <= cp <= 0xFFEF
        ):
            return True
    return False


def resolve_input_path(raw: str, field: str) -> Path:
    if not raw or not isinstance(raw, str):
        raise RenderError("MISSING_INPUT", f"Missing path for '{field}'.", f"Provide a valid relative path for '{field}'.")
    if "://" in raw:
        raise RenderError("REMOTE_URL_FORBIDDEN", f"Remote URL forbidden for '{field}'.", "Upload local file to sandbox workspace.")
    p = Path(raw)
    if not p.is_file():
        raise RenderError("FILE_NOT_FOUND", f"File not found: {raw}", "Upload the file to workspace and verify relative path.", {"field": field, "path": raw})
    return p


def load_font(text: str, size: int) -> tuple[ImageFont.FreeTypeFont, bool]:
    candidates = [FONT_NOTO_SC, FONT_SCRIPT] if contains_cjk(text) else [FONT_SCRIPT, FONT_NOTO_SC]
    for p in candidates:
        if p.is_file():
            try:
                return ImageFont.truetype(str(p), max(10, int(size))), True
            except OSError:
                continue
    return ImageFont.load_default(), False


def cover_crop_image(
    img: Image.Image, target_w: int, target_h: int, focus: tuple[float, float], zoom: float = 1.0
) -> Image.Image:
    src_w, src_h = img.size
    fx = float(np.clip(focus[0], 0.0, 1.0))
    fy = float(np.clip(focus[1], 0.0, 1.0))
    zm = max(1.0, float(zoom))
    scale = max(target_w / max(1, src_w), target_h / max(1, src_h)) * zm
    crop_w = max(1, min(src_w, int(round(target_w / scale))))
    crop_h = max(1, min(src_h, int(round(target_h / scale))))
    x0 = int(round(np.clip(fx * src_w - crop_w * 0.5, 0.0, max(0.0, src_w - crop_w))))
    y0 = int(round(np.clip(fy * src_h - crop_h * 0.5, 0.0, max(0.0, src_h - crop_h))))
    return img.crop((x0, y0, x0 + crop_w, y0 + crop_h)).resize((target_w, target_h), Image.Resampling.LANCZOS)


def to_film_grayscale(img_rgb: Image.Image) -> Image.Image:
    """Crisp editorial monochrome silver-gelatin film tone."""
    g = ImageOps.grayscale(img_rgb)
    g = ImageEnhance.Contrast(g).enhance(1.16)
    return g.convert("RGB")


def to_vivid_color(img_rgb: Image.Image) -> Image.Image:
    c = ImageEnhance.Color(img_rgb).enhance(1.14)
    c = ImageEnhance.Contrast(c).enhance(1.06)
    return c


def cubic_ease_in_out(t: float) -> float:
    t = float(np.clip(t, 0.0, 1.0))
    if t < 0.5:
        return 4.0 * t * t * t
    return 1.0 - ((-2.0 * t + 2.0) ** 3) / 2.0


def build_forest_backdrop(bg_rgb: tuple[int, int, int]) -> np.ndarray:
    """Deep moody forest-green backdrop with subtle atmospheric glow around clock center."""
    yy, xx = np.mgrid[0:CANVAS_H, 0:CANVAS_W].astype(np.float32)
    dx = (xx - CLOCK_CX) / 560.0
    dy = (yy - CLOCK_CY) / 420.0
    glow = np.exp(-(dx * dx + dy * dy) * 1.35)
    base = np.zeros((CANVAS_H, CANVAS_W, 3), dtype=np.float32)
    base[..., 0] = bg_rgb[0] + glow * 10.0
    base[..., 1] = bg_rgb[1] + glow * 19.0
    base[..., 2] = bg_rgb[2] + glow * 12.0
    return np.clip(base / 255.0, 0.0, 1.0)


def make_rounded_mask(w: int, h: int, radius: int) -> Image.Image:
    ss = 2
    m = Image.new("L", (w * ss, h * ss), 0)
    d = ImageDraw.Draw(m)
    d.rounded_rectangle([0, 0, w * ss - 1, h * ss - 1], radius=radius * ss, fill=255)
    return m.resize((w, h), Image.Resampling.LANCZOS)


def render_letter_column(text: str) -> tuple[Image.Image, bool]:
    """Render italic handwritten letter column on right side (x: 828..1258)."""
    col_w = 432
    col_h = 560
    layer = Image.new("RGBA", (col_w, col_h), (0, 0, 0, 0))
    sh = Image.new("RGBA", (col_w, col_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    sdraw = ImageDraw.Draw(sh)

    raw_lines = [ln.strip() for ln in text.replace("|", "\n").splitlines() if ln.strip()]
    if not raw_lines:
        raw_lines = [ln.strip() for ln in DEFAULT_LETTER.splitlines()]

    # Wrap long lines gracefully so nothing clips past right margin or creates awkward 1-word orphans
    wrapped: list[str] = []
    for ln in raw_lines:
        is_cjk = contains_cjk(ln)
        max_len = 14 if is_cjk else 28
        if len(ln) <= max_len:
            wrapped.append(ln)
        elif is_cjk:
            for k in range(0, len(ln), max_len):
                wrapped.append(ln[k : k + max_len])
        else:
            words = ln.split()
            cur = ""
            for w_tok in words:
                if not cur:
                    cur = w_tok
                elif len(cur) + 1 + len(w_tok) <= max_len:
                    cur = cur + " " + w_tok
                else:
                    wrapped.append(cur)
                    cur = w_tok
            if cur:
                wrapped.append(cur)
    wrapped = wrapped[:14]

    has_cjk = any(contains_cjk(ln) for ln in wrapped)
    fs = 24 if has_cjk else 31
    if len(wrapped) > 10:
        fs = int(round(fs * 0.88))
    font, ok = load_font("中文" if has_cjk else "letter", fs)

    line_step = int(round(fs * (1.55 if has_cjk else 1.24)))
    total_h = line_step * len(wrapped)
    start_y = max(24, int(round((col_h - total_h) * 0.56)))

    for idx, ln in enumerate(wrapped):
        y = start_y + idx * line_step
        x = 16
        sdraw.text((x + 1, y + 2), ln, font=font, fill=(0, 6, 2, 190))
        draw.text((x, y), ln, font=font, fill=(236, 242, 234, 236))

    comp = Image.alpha_composite(sh.filter(ImageFilter.GaussianBlur(radius=1.8)), layer)
    return comp, ok


def draw_double_rounded_frame(
    canvas: Image.Image,
    rect: tuple[float, float, float, float],
    radius: float,
    alpha: float = 1.0,
) -> None:
    """Draw signature double-stroked rounded frame (slate outer + bright inner hairline)."""
    if alpha <= 0.01:
        return
    x0, y0, x1, y1 = rect
    ov = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    a_out = int(round(220 * alpha))
    a_in = int(round(235 * alpha))
    d.rounded_rectangle([x0 - 5, y0 - 5, x1 + 5, y1 + 5], radius=radius + 5, outline=(*FRAME_SLATE, a_out), width=2)
    d.rounded_rectangle([x0, y0, x1, y1], radius=radius, outline=(*FRAME_LIGHT, a_in), width=2)
    canvas.alpha_composite(ov)


def paste_card(
    canvas: Image.Image,
    img_rgb: Image.Image,
    cx: float,
    cy: float,
    w: int,
    h: int,
    radius: int = 8,
    glow_alpha: float = 0.0,
    double_frame: bool = False,
) -> None:
    w = max(8, int(round(w)))
    h = max(8, int(round(h)))
    card = img_rgb.resize((w, h), Image.Resampling.BILINEAR).convert("RGBA")
    mask = make_rounded_mask(w, h, radius)
    card.putalpha(mask)

    x0 = int(round(cx - w * 0.5))
    y0 = int(round(cy - h * 0.5))

    # Crisp subtle drop shadow
    sh = Image.new("RGBA", (w + 16, h + 16), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sh)
    sd.rounded_rectangle([8, 8, w + 8, h + 8], radius=radius, fill=(2, 6, 3, 130))
    sh = sh.filter(ImageFilter.GaussianBlur(radius=4.0))
    canvas.alpha_composite(sh, dest=(x0 - 6, y0 - 4))
    canvas.alpha_composite(card, dest=(x0, y0))

    # Hairline border or double-stroked hero border
    ov = Image.new("RGBA", (w + 18, h + 18), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    if double_frame:
        od.rounded_rectangle([4, 4, w + 14, h + 14], radius=radius + 4, outline=(*FRAME_SLATE, 225), width=2)
        od.rounded_rectangle([9, 9, w + 9, h + 9], radius=radius, outline=(*FRAME_LIGHT, 245), width=2)
    else:
        border_col = (240, 250, 248, int(125 + 125 * glow_alpha))
        od.rounded_rectangle([9, 9, w + 9, h + 9], radius=radius, outline=border_col, width=2 if glow_alpha > 0.1 else 1)
    canvas.alpha_composite(ov, dest=(x0 - 9, y0 - 9))


def compute_clock_hand_angle(t_sec: float) -> float:
    """Smoothly sweep clock hand to each of the 12 exact reveal beat angles (1 o'clock -> 12 o'clock)."""
    # Index 0 is 1 o'clock (-60 deg), ..., Index 11 is 12 o'clock (+270 deg)
    angles = [-math.pi / 3.0 + i * (math.pi / 6.0) for i in range(12)]
    if t_sec <= REVEAL_BEATS[0]:
        u = cubic_ease_in_out(t_sec / max(0.01, REVEAL_BEATS[0]))
        return -math.pi / 2.0 + (angles[0] - (-math.pi / 2.0)) * u
    for i in range(11):
        if t_sec < REVEAL_BEATS[i + 1]:
            span = REVEAL_BEATS[i + 1] - REVEAL_BEATS[i]
            # Linger briefly on beat then glide smoothly to next beat
            u = cubic_ease_in_out(max(0.0, (t_sec - REVEAL_BEATS[i] - span * 0.15) / max(0.02, span * 0.85)))
            return angles[i] + (angles[i + 1] - angles[i]) * u
    return angles[-1]


def draw_clock_hand_and_ticks(canvas: Image.Image, angle: float, alpha: float = 1.0) -> None:
    if alpha <= 0.01:
        return
    ov = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)

    # Crisp white 12 / 3 / 6 / 9 cardinal ticks just like live.jpg
    tick_a = int(round(235 * alpha))
    for k in range(4):
        th = -math.pi / 2.0 + k * (math.pi / 2.0)
        x1 = CLOCK_CX + math.cos(th) * 116.0
        y1 = CLOCK_CY + math.sin(th) * 112.0
        x2 = CLOCK_CX + math.cos(th) * 144.0
        y2 = CLOCK_CY + math.sin(th) * 140.0
        d.line([(x1, y1), (x2, y2)], fill=(255, 255, 255, tick_a), width=4)

    # Delicate dotted/dashed luminous clock hand sweeping from center to ring radius
    hand_len = 228.0
    dots = 22
    for i in range(1, dots + 1):
        r = (i / dots) * hand_len
        px = CLOCK_CX + math.cos(angle) * r
        py = CLOCK_CY + math.sin(angle) * r
        rad = 3.2 if (i % 3 == 0 or i == dots) else 2.1
        d.ellipse([px - rad, py - rad, px + rad, py + rad], fill=(255, 255, 255, int(round(245 * alpha))))

    # Tiny glowing tip & center pivot
    tip_x = CLOCK_CX + math.cos(angle) * (hand_len + 8.0)
    tip_y = CLOCK_CY + math.sin(angle) * (hand_len + 8.0)
    d.ellipse([tip_x - 4.5, tip_y - 4.5, tip_x + 4.5, tip_y + 4.5], fill=(255, 255, 255, int(round(250 * alpha))))
    d.ellipse([CLOCK_CX - 6, CLOCK_CY - 6, CLOCK_CX + 6, CLOCK_CY + 6], fill=(255, 255, 255, int(round(250 * alpha))))
    d.ellipse([CLOCK_CX - 3, CLOCK_CY - 3, CLOCK_CX + 3, CLOCK_CY + 3], fill=(40, 62, 70, int(round(250 * alpha))))

    canvas.alpha_composite(ov)


def sample_zoomed_pair(color_os: Image.Image, gray_os: Image.Image, prog: float) -> tuple[np.ndarray, np.ndarray]:
    ow, oh = color_os.size
    scale = 1.0 + 0.055 * prog
    base_scale = ow / CANVAS_W
    cw = (CANVAS_W / scale) * base_scale
    ch = (CANVAS_H / scale) * base_scale
    x0 = (ow - cw) * 0.5
    y0 = (oh - ch) * 0.5
    box = (x0, y0, x0 + cw, y0 + ch)
    c_arr = np.asarray(color_os.crop(box).resize((CANVAS_W, CANVAS_H), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0
    g_arr = np.asarray(gray_os.crop(box).resize((CANVAS_W, CANVAS_H), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0
    return c_arr, g_arr


def build_geometric_reveal_mask(seg_idx: int, u: float, xn: np.ndarray, yn: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return (color_mask [0..1], edge_glow [0..1]) for each of the 7 Phase-3 geometric reveal modes."""
    e = cubic_ease_in_out(u)
    feather = 0.018

    if seg_idx == 0:
        # 0: Sliding square window moving left-to-right while expanding
        cx = -0.32 + 0.64 * e
        cy = 0.04 * math.sin(e * math.pi)
        half_w = 0.24 + 0.42 * e
        half_h = half_w * (CANVAS_W / CANVAS_H) * 0.72
        dist = np.maximum(np.abs(xn - cx) / max(0.05, half_w), np.abs(yn - cy) / max(0.05, half_h))
        mask = np.clip((1.0 - dist) / 0.04, 0.0, 1.0)
        edge = np.exp(-(((dist - 1.0) / 0.025) ** 2))
    elif seg_idx == 1:
        # 1: Horizontal split expand outward from central vertical seam
        half = 0.06 + 0.96 * e
        dist = np.abs(xn) - half
        mask = np.clip(-dist / feather, 0.0, 1.0)
        edge = np.exp(-((dist / 0.012) ** 2))
    elif seg_idx == 2:
        # 2: Diagonal ribbon sweep across frame
        diag = xn * 0.80 + yn * 0.60
        center = -1.10 + 2.20 * e
        half_band = 0.26 + 0.36 * e
        dist = np.abs(diag - center) - half_band
        mask = np.clip(-dist / (feather * 1.4), 0.0, 1.0)
        edge = np.exp(-((dist / 0.016) ** 2))
    elif seg_idx == 3:
        # 3: Radial circle expand from center
        rad = np.sqrt((xn * (CANVAS_W / CANVAS_H)) ** 2 + yn ** 2)
        target_r = 0.16 + 1.85 * e
        dist = rad - target_r
        mask = np.clip(-dist / 0.035, 0.0, 1.0)
        edge = np.exp(-((dist / 0.020) ** 2))
    elif seg_idx == 4:
        # 4: Iris contract (outer color closes smoothly inward, revealing full frame!)
        rad = np.sqrt((xn * (CANVAS_W / CANVAS_H)) ** 2 + yn ** 2)
        inner_r = max(0.0, 1.55 * (1.0 - e * 1.08))
        dist = inner_r - rad
        mask = np.clip(-dist / 0.035, 0.0, 1.0)
        edge = np.exp(-((dist / 0.020) ** 2)) * (1.0 if inner_r > 0.04 else 0.0)
    elif seg_idx == 5:
        # 5: Horizontal band reveal opening vertically from cinema center strip
        half_y = 0.10 + 0.94 * e
        dist = np.abs(yn) - half_y
        mask = np.clip(-dist / feather, 0.0, 1.0)
        edge = np.exp(-((dist / 0.014) ** 2))
    else:
        # 6: Full bloom (dramatic radial + luminance color surge to full vivid finale)
        rad = np.sqrt((xn * 1.35) ** 2 + yn ** 2)
        target_r = 0.22 + 2.10 * min(1.0, e * 1.25)
        dist = rad - target_r
        mask = np.clip(-dist / 0.06, 0.0, 1.0)
        edge = np.exp(-((dist / 0.035) ** 2)) * max(0.0, 1.0 - e)

    return mask[..., None], (edge * 0.24)[..., None]


def make_qa_contact_sheet(frames: list[tuple[int, float, np.ndarray]], out_path: Path) -> None:
    cols, rows = 3, 2
    tile_w, tile_h = 426, 240
    hdr_h = 30
    gap = 10
    sheet_w = cols * tile_w + (cols + 1) * gap
    sheet_h = rows * (tile_h + hdr_h) + (rows + 1) * gap
    sheet = Image.new("RGB", (sheet_w, sheet_h), (12, 16, 12))
    draw = ImageDraw.Draw(sheet)
    label_font, _ = load_font("中文", 15)

    for idx, (fidx, tsec, arr) in enumerate(frames[:6]):
        r, c = divmod(idx, cols)
        ox = gap + c * (tile_w + gap)
        oy = gap + r * (tile_h + hdr_h + gap)
        draw.rectangle([ox, oy, ox + tile_w, oy + hdr_h], fill=(22, 30, 24))
        phase = "P1 Clock" if tsec < GATHER_START else ("P2 Gather" if tsec < PHASE3_START else "P3 Reveal")
        draw.text((ox + 10, oy + 6), f"{phase}  |  f{fidx:03d}  |  t={tsec:.2f}s", font=label_font, fill=(236, 242, 236))
        thumb = Image.fromarray(arr).resize((tile_w, tile_h), Image.Resampling.LANCZOS)
        sheet.paste(thumb, (ox, oy + hdr_h))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, format="PNG")


def run_render(cfg: dict[str, Any], out_dir: Path) -> dict[str, Any]:
    photos_raw = cfg.get("photos")
    if isinstance(photos_raw, str):
        photos_list = [photos_raw]
    elif isinstance(photos_raw, list) and photos_raw:
        photos_list = [str(p).strip() for p in photos_raw if str(p).strip()]
    else:
        single = cfg.get("photo") or cfg.get("source")
        photos_list = [str(single).strip()] if single else []

    if not photos_list:
        raise RenderError("MISSING_PHOTOS", "At least one photo path is required in `photos`.", "Pass `photos: [\"inputs/p1.jpg\", ...]`.")

    resolved_paths = [resolve_input_path(p, f"photos[{i}]") for i, p in enumerate(photos_list)]
    src_images: list[Image.Image] = []
    for i, p in enumerate(resolved_paths):
        try:
            src_images.append(ImageOps.exif_transpose(Image.open(p)).convert("RGB"))
        except Exception as exc:
            raise RenderError("INVALID_PHOTO", f"Cannot decode photos[{i}]: {exc}", "Provide valid JPG/PNG/WebP images.")

    # Parse right-side handwritten letter
    letter_raw = cfg.get("letter", cfg.get("text", DEFAULT_LETTER))
    if isinstance(letter_raw, list):
        letter_text = "\n".join(str(x).strip() for x in letter_raw if str(x).strip()) or DEFAULT_LETTER
    else:
        letter_text = str(letter_raw).strip() or DEFAULT_LETTER

    bg_rgb = parse_hex_color(cfg.get("bg_color", "#040b04"), BG_FOREST)

    # Optional per-photo focuses
    focus_cfg = cfg.get("focus")
    user_focuses: list[tuple[float, float]] = []
    if isinstance(focus_cfg, list) and focus_cfg:
        if isinstance(focus_cfg[0], (int, float)) and len(focus_cfg) >= 2:
            user_focuses = [(float(focus_cfg[0]), float(focus_cfg[1]))]
        elif isinstance(focus_cfg[0], (list, tuple)):
            for f in focus_cfg:
                if isinstance(f, (list, tuple)) and len(f) >= 2:
                    user_focuses.append((float(f[0]), float(f[1])))

    n_src = len(src_images)

    def get_slot_image(slot_idx: int, total_slots: int = 12) -> tuple[Image.Image, tuple[float, float], float]:
        if slot_idx == 0:
            src_idx = 0
            cycle_num = 0
        elif n_src > total_slots + 1:
            # Spread remaining photos[1..] evenly across slots when >13 photos are uploaded
            rem = n_src - 1
            src_idx = 1 + int(round((slot_idx - 1) * (rem - 1) / float(max(1, total_slots - 1))))
            cycle_num = 0
        else:
            src_idx = slot_idx % n_src
            cycle_num = slot_idx // n_src
        if slot_idx < len(user_focuses):
            foc = user_focuses[slot_idx]
        elif cycle_num == 0 and src_idx < len(user_focuses):
            foc = user_focuses[src_idx]
        else:
            foc = VARIED_FOCUSES[slot_idx % len(VARIED_FOCUSES)]
        zm = 1.0 + 0.14 * min(cycle_num, 2)
        return src_images[src_idx], foc, zm

    # 1. Center hero photo (slot 0)
    hero_src, hero_foc, _ = get_slot_image(0)
    hero_color = to_vivid_color(cover_crop_image(hero_src, 224, 166, hero_foc))
    hero_gather_bg = to_vivid_color(cover_crop_image(hero_src, 610, 440, hero_foc))

    # 2. 12 clock-face thumbnail pairs (color + grayscale), slots 1..12
    # Slightly varied editorial aspect proportions around 150x114 for organic collage rhythm
    tile_sizes = [
        (152, 114), (144, 112), (156, 116), (146, 118),
        (152, 112), (148, 116), (154, 114), (144, 114),
        (156, 116), (146, 114), (152, 116), (150, 112),
    ]
    ring_tiles: list[dict[str, Any]] = []
    for i in range(12):
        slot_src, slot_foc, slot_zm = get_slot_image(i + 1, total_slots=12)
        tw, th = tile_sizes[i]
        base_c = to_vivid_color(cover_crop_image(slot_src, tw, th, slot_foc, zoom=slot_zm))
        base_g = to_film_grayscale(base_c)
        # Position i=0 at 1 o'clock (-60 deg) clockwise through i=11 at 12 o'clock (-90 deg)
        ang = -math.pi / 3.0 + i * (math.pi / 6.0)
        tx = CLOCK_CX + RING_RX * math.cos(ang)
        ty = CLOCK_CY + RING_RY * math.sin(ang)
        ring_tiles.append({
            "color": base_c,
            "gray": base_g,
            "w": tw,
            "h": th,
            "x": tx,
            "y": ty,
            "ang": ang,
            "beat": REVEAL_BEATS[i],
        })

    # 3. 7 Phase-3 fullscreen photo pairs (oversampled 1.07x for smooth push-in)
    os_w = int(round(CANVAS_W * 1.07))
    os_h = int(round(CANVAS_H * 1.07))
    p3_pairs: list[tuple[Image.Image, Image.Image]] = []
    for s in range(7):
        slot_src, slot_foc, slot_zm = get_slot_image(s + 1 if n_src > 1 else 0, total_slots=7)
        full_c = to_vivid_color(cover_crop_image(slot_src, os_w, os_h, slot_foc, zoom=slot_zm))
        full_g = to_film_grayscale(full_c)
        p3_pairs.append((full_c, full_g))

    # Pre-render backdrop & handwritten letter column
    backdrop_u8 = np.clip(np.rint(build_forest_backdrop(bg_rgb) * 255.0), 0, 255).astype(np.uint8)
    backdrop_pil = Image.fromarray(backdrop_u8, mode="RGB").convert("RGBA")
    letter_img, glyph_ok = render_letter_column(letter_text)

    # Precompute normalized grids for Phase-3 geometric masks
    yy, xx = np.mgrid[0:CANVAS_H, 0:CANVAS_W].astype(np.float32)
    xn = (xx / (CANVAS_W - 1.0) - 0.5) * 2.0
    yn = (yy / (CANVAS_H - 1.0) - 0.5) * 2.0

    # Audio resolution: explicit bgm_path or bundled assets/reference.m4a, else silent MP4 (-an)
    audio_mode = str(cfg.get("audio_mode", "reference")).strip().lower()
    bgm_raw = cfg.get("bgm_path") or cfg.get("audio")
    audio_input_path: Path | None = None
    audio_source = "silent"
    if audio_mode != "mute":
        if bgm_raw:
            audio_input_path = resolve_input_path(str(bgm_raw), "bgm_path")
            audio_source = "custom_bgm"
        else:
            for cand_name in ("reference.m4a", "reference.mp3", "reference.wav"):
                cand = SKILL_ROOT / "assets" / cand_name
                if cand.is_file():
                    audio_input_path = cand
                    audio_source = "reference_bgm"
                    break

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RenderError("FFMPEG_NOT_FOUND", "ffmpeg is not installed in PATH.", "Ensure ffmpeg is available in the sandbox.")

    outputs_dir = out_dir / "outputs"
    work_dir = out_dir / "work"
    outputs_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    mp4_path = outputs_dir / "final.mp4"
    qa_path = work_dir / "qa_keyframes.png"

    cmd = [
        ffmpeg_bin,
        "-y",
        "-loglevel",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{CANVAS_W}x{CANVAS_H}",
        "-r",
        str(FPS),
        "-i",
        "pipe:0",
    ]
    if audio_input_path is not None:
        cmd.extend(["-i", str(audio_input_path)])
    cmd.extend(["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", "-preset", "medium", "-movflags", "+faststart"])
    if audio_input_path is not None:
        cmd.extend(["-c:a", "aac", "-b:a", "128k", "-shortest"])
    else:
        cmd.append("-an")
    cmd.append(str(mp4_path))

    # 6 representative QA frames across all 3 phases:
    # P1 early (0.50s), P1 mid (2.80s), P1 late (5.80s), P2 gather (7.80s), P3 diagonal (10.85s), P3 band/bloom (13.35s)
    qa_indices = {15, 84, 174, 234, 326, 401}
    qa_frames: list[tuple[int, float, np.ndarray]] = []

    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, shell=False)
    assert proc.stdin is not None
    try:
        for f_idx in range(TOTAL_FRAMES):
            t_sec = f_idx / FPS

            if t_sec < PHASE3_START:
                canvas = backdrop_pil.copy()

                if t_sec < GATHER_START:
                    # Phase 1: Clock face color reveal
                    for tile in ring_tiles:
                        dt = t_sec - tile["beat"]
                        if dt <= 0.0:
                            img_use = tile["gray"]
                            pop = 1.0
                            glow = 0.0
                        elif dt < 0.24:
                            u_col = cubic_ease_in_out(dt / 0.24)
                            img_use = Image.blend(tile["gray"], tile["color"], u_col)
                            pop = 1.0 + 0.055 * math.sin((dt / 0.24) * math.pi)
                            glow = math.sin((dt / 0.24) * math.pi)
                        else:
                            img_use = tile["color"]
                            pop = 1.0
                            glow = 0.0
                        paste_card(
                            canvas,
                            img_use,
                            tile["x"],
                            tile["y"],
                            int(round(tile["w"] * pop)),
                            int(round(tile["h"] * pop)),
                            radius=6,
                            glow_alpha=glow,
                        )

                    # Central full-color hero photo with double-stroked rounded frame
                    paste_card(canvas, hero_color, CLOCK_CX, CLOCK_CY, 224, 166, radius=10, double_frame=True)

                    # Sweeping dotted white clock hand & cardinal ticks
                    hand_ang = compute_clock_hand_angle(t_sec)
                    draw_clock_hand_and_ticks(canvas, hand_ang, alpha=1.0)

                    # Right-side italic handwritten letter column
                    canvas.alpha_composite(letter_img, dest=(828, 86))
                else:
                    # Phase 2: Cubic ease gather of all 12 frames into center inside expanding rounded frame
                    u = float(np.clip((t_sec - GATHER_START) / GATHER_DUR, 0.0, 1.0))
                    e = cubic_ease_in_out(u)

                    # Expanding rounded-frame backdrop card (faithful to live.jpg Frame 4!)
                    if e > 0.12:
                        bg_u = cubic_ease_in_out((e - 0.12) / 0.88)
                        gw = int(round(240 + (590 - 240) * bg_u))
                        gh = int(round(176 + (430 - 176) * bg_u))
                        # Final zoom-to-fullscreen kick in last 14% of Phase 2
                        if u > 0.84:
                            zk = cubic_ease_in_out((u - 0.84) / 0.16)
                            gw = int(round(gw + (CANVAS_W - gw) * zk))
                            gh = int(round(gh + (CANVAS_H - gh) * zk))
                        cx_box = CLOCK_CX + (CANVAS_W * 0.5 - CLOCK_CX) * (cubic_ease_in_out(max(0.0, (u - 0.78) / 0.22)))
                        paste_card(canvas, hero_gather_bg, cx_box, CLOCK_CY, gw, gh, radius=max(2, int(round(28 * (1.0 - max(0.0, (u - 0.84) / 0.16))))), double_frame=True)

                    # Converging 12 colored thumbnails smoothly moving inward to center
                    cx_target = CLOCK_CX + (CANVAS_W * 0.5 - CLOCK_CX) * cubic_ease_in_out(max(0.0, (u - 0.78) / 0.22))
                    for idx_t, tile in enumerate(ring_tiles):
                        px = tile["x"] + (cx_target - tile["x"]) * e
                        py = tile["y"] + (CLOCK_CY - tile["y"]) * e
                        # Slight spiral stagger for silky depth
                        stagger_s = 1.0 - 0.18 * e + 0.04 * math.sin(idx_t * 0.9) * (1.0 - e)
                        if u < 0.90:
                            paste_card(
                                canvas,
                                tile["color"],
                                px,
                                py,
                                int(round(tile["w"] * stagger_s)),
                                int(round(tile["h"] * stagger_s)),
                                radius=6,
                            )

                    # Clock hand gently fades out during gather
                    draw_clock_hand_and_ticks(canvas, compute_clock_hand_angle(GATHER_START), alpha=max(0.0, 1.0 - u * 1.4))

                    # Letter column stays readable through mid-gather then softly fades out before fullscreen
                    let_alpha = 1.0 if u < 0.62 else max(0.0, 1.0 - (u - 0.62) / 0.30)
                    if let_alpha > 0.02:
                        if let_alpha >= 0.99:
                            canvas.alpha_composite(letter_img, dest=(828, 86))
                        else:
                            l_copy = letter_img.copy()
                            la = l_copy.split()[3].point(lambda v: int(v * let_alpha))
                            l_copy.putalpha(la)
                            canvas.alpha_composite(l_copy, dest=(828, 86))

                frame_u8 = np.asarray(canvas.convert("RGB"), dtype=np.uint8)
            else:
                # Phase 3: 7 dramatic fullscreen grayscale-to-color geometric mask reveal segments
                seg_idx = 6
                for s in range(7):
                    if PHASE3_CUTS[s] <= t_sec < PHASE3_CUTS[s + 1]:
                        seg_idx = s
                        break
                seg_t0 = PHASE3_CUTS[seg_idx]
                seg_t1 = PHASE3_CUTS[seg_idx + 1]
                u = float(np.clip((t_sec - seg_t0) / max(0.01, seg_t1 - seg_t0), 0.0, 1.0))

                c_f, g_f = sample_zoomed_pair(p3_pairs[seg_idx][0], p3_pairs[seg_idx][1], u)
                mask, edge = build_geometric_reveal_mask(seg_idx, u, xn, yn)
                out_f = c_f * mask + g_f * (1.0 - mask) + edge * np.array([0.82, 0.94, 0.96], dtype=np.float32)
                frame_u8 = np.clip(np.rint(out_f * 255.0), 0, 255).astype(np.uint8)

            proc.stdin.write(frame_u8.tobytes())
            if f_idx in qa_indices:
                qa_frames.append((f_idx, t_sec, frame_u8.copy()))

        proc.stdin.close()
        stderr_bytes = proc.stderr.read() if proc.stderr else b""
        ret = proc.wait()
        if ret != 0:
            raise RenderError(
                "FFMPEG_ENCODE_FAILED",
                f"ffmpeg exited with status {ret}.",
                "Verify ffmpeg and input audio format.",
                {"stderr": stderr_bytes.decode("utf-8", errors="replace")[:500]},
            )
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
        raise

    qa_frames.sort(key=lambda item: item[0])
    make_qa_contact_sheet(qa_frames, qa_path)

    cwd = Path.cwd().resolve()
    try:
        rel_mp4 = mp4_path.resolve().relative_to(cwd).as_posix()
        rel_qa = qa_path.resolve().relative_to(cwd).as_posix()
    except ValueError:
        rel_mp4 = mp4_path.as_posix()
        rel_qa = qa_path.as_posix()

    return {
        "status": "success",
        "artifact": {
            "type": "video/mp4",
            "relative_path": rel_mp4,
            "width": CANVAS_W,
            "height": CANVAS_H,
            "fps": FPS,
            "frames": TOTAL_FRAMES,
            "duration_sec": round(TOTAL_FRAMES / FPS, 3),
            "has_audio": audio_input_path is not None,
        },
        "qa": {
            "keyframes_relative_path": rel_qa,
        },
        "metadata": {
            "photo_count": len(src_images),
            "reveal_beats_sec": REVEAL_BEATS,
            "phase3_segments": 7,
            "audio_source": audio_source,
        },
        "checks": {
            "glyph_coverage": "ok" if glyph_ok else "partial",
            "external_network_urls": 0,
        },
        "visual_review": "not_performed",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Twelve Clock Color Reveal (live) offline renderer.")
    parser.add_argument("--out", required=True, help="Output directory inside workspace.")
    parser.add_argument("--config-json", dest="config_json", default=None, help="JSON config string.")
    parser.add_argument("--config", dest="config_path", default=None, help="Optional JSON config file or '-' for stdin.")
    args = parser.parse_args()

    try:
        if args.config_json is not None:
            cfg = json.loads(args.config_json)
        elif args.config_path == "-":
            cfg = json.loads(sys.stdin.read())
        elif args.config_path is not None:
            cfg = json.loads(Path(args.config_path).read_text(encoding="utf-8"))
        else:
            raise RenderError("MISSING_CONFIG", "No --config-json provided.", "Pass task parameters via --config-json '<json>'.")
        if not isinstance(cfg, dict):
            raise RenderError("INVALID_CONFIG", "Config root must be a JSON object.", "Pass a JSON object.")

        emit_json(run_render(cfg, Path(args.out)))
        return 0
    except RenderError as err:
        emit_json({"status": "failed", "error": {"code": err.code, "message": err.message, "remedy": err.remedy, "details": err.details}})
        return 1
    except json.JSONDecodeError as exc:
        emit_json({"status": "failed", "error": {"code": "INVALID_JSON", "message": f"Invalid JSON: {exc}", "remedy": "Ensure valid JSON in --config-json.", "details": {}}})
        return 1
    except Exception as exc:
        emit_json({"status": "failed", "error": {"code": "UNEXPECTED_ERROR", "message": str(exc), "remedy": "Check inputs and retry once.", "details": {}}})
        return 1


if __name__ == "__main__":
    sys.exit(main())
