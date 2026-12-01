#!/usr/bin/env python3
"""Clean-room Wanzi 4x3 sprite-sheet layer extractor and verifier.

Aligns the 12 cells of a 4x3 Wanzi sprite sheet onto a canonical 240x240
working canvas, reconstructs a faceless cream body base (`body-base.png`),
extracts semantic transparent layers (eyes, mouths, blush, accessories),
downsamples with crisp NEAREST filtering to 96x96 RGBA PNGs, and writes
`manifest.json` plus an optional inspection preview sheet.
"""

from __future__ import annotations

import argparse
import json
from collections import deque
from pathlib import Path
from typing import Iterable

import numpy as np
from PIL import Image, ImageDraw, ImageFont

DEFAULT_SOURCE = (
    "/Users/jeonchoi/.gemini/antigravity/brain/"
    "5b96f1ed-9118-48f5-9929-1d8b17fa37cc/.user_uploaded/"
    "media_1796126536092_531af444.png"
)
DEFAULT_OUT_DIR = Path("frontend/web/assets/wanzi")

WORK_SIZE = 240
OUT_SIZE = 96
TARGET_CX = 120
TARGET_BOT = 224

# Coarse row/column bounds on the 1024x682 4x3 sprite sheet
ROW_FULL_Y = [(0, 245), (245, 460), (460, 682)]
ROW_BODY_Y = [(65, 230), (278, 443), (489, 654)]
COL_FULL_X = [(0, 265), (265, 510), (510, 755), (755, 1024)]

# 10 cells without foreground cookie/hands on bottom
BASE_BODY_CELLS = [
    (0, 0), (0, 1), (0, 2), (0, 3),
    (1, 0), (1, 1), (1, 2), (1, 3),
    (2, 0), (2, 2),
]

CREAM_FILL_RGBA = np.array([254, 235, 227, 255], dtype=np.uint8)

EXPECTED_LAYERS = [
    "body-base.png",
    "eyes-round.png",
    "eyes-squint.png",
    "eyes-closed.png",
    "eyes-half.png",
    "eyes-wink.png",
    "mouth-omega.png",
    "mouth-smile.png",
    "mouth-open.png",
    "mouth-frown.png",
    "mouth-flat.png",
    "mouth-sleep.png",
    "blush-round.png",
    "blush-slash.png",
    "acc-question.png",
    "acc-anger.png",
    "acc-sparkle.png",
    "acc-zzz.png",
    "acc-cookie.png",
    "acc-hands.png",
]

PALETTE_SWATCHES = [
    ("cream", (254, 235, 227), (215, 180, 197), (66, 47, 66)),
    ("lavender", (236, 226, 255), (195, 174, 229), (66, 47, 78)),
    ("sky", (218, 242, 255), (170, 206, 235), (47, 62, 84)),
    ("mint", (217, 247, 232), (168, 214, 194), (45, 72, 62)),
    ("blush", (255, 225, 235), (229, 179, 199), (78, 47, 64)),
    ("butter", (255, 245, 206), (227, 204, 146), (76, 60, 42)),
    ("coral", (255, 226, 212), (228, 179, 162), (79, 50, 46)),
    ("slate", (224, 230, 242), (179, 189, 209), (47, 53, 69)),
]

STATE_SAMPLES = [
    ("idle", "round", "omega", "round", "none"),
    ("thinking", "round", "frown", "round", "question"),
    ("running", "half", "flat", "round", "none"),
    ("done", "round", "open", "round", "sparkle"),
    ("blocked", "squint", "frown", "round", "anger"),
    ("wait_auth", "round", "frown", "round", "question"),
    ("sleeping", "closed", "sleep", "slash", "zzz"),
]


def _binarize_alpha(rgba: np.ndarray, threshold: int = 128) -> np.ndarray:
    out = rgba.copy()
    mask = out[:, :, 3] >= threshold
    out[~mask] = [0, 0, 0, 0]
    out[mask, 3] = 255
    return out


def _align_cells(src_rgba: np.ndarray) -> dict[tuple[int, int], np.ndarray]:
    aligned: dict[tuple[int, int], np.ndarray] = {}
    for r in range(3):
        by0, by1 = ROW_BODY_Y[r]
        fy0, fy1 = ROW_FULL_Y[r]
        for c in range(4):
            fx0, fx1 = COL_FULL_X[c]
            sub_b = src_rgba[by0:by1, fx0:fx1]
            mask = sub_b[:, :, 3] > 160
            # Exclude top-left sparkle ([1,2]) and top-right anger ([1,0]) from body bbox
            if (r, c) == (1, 2):
                mask[:40, :45] = False
            if (r, c) == (1, 0):
                mask[:30, 175:] = False

            ys, xs = np.where(mask)
            if len(ys) == 0:
                raise RuntimeError(f"Empty body mask for cell ({r}, {c})")

            cx = fx0 + round((int(xs.min()) + int(xs.max())) / 2.0)
            bot = by0 + int(ys.max())

            canvas = np.zeros((WORK_SIZE, WORK_SIZE, 4), dtype=np.uint8)
            sub_f = src_rgba[fy0:fy1, fx0:fx1]
            sh, sw = sub_f.shape[:2]
            dx = TARGET_CX - (cx - fx0)
            dy = TARGET_BOT - (bot - fy0)

            sx0 = max(0, -dx)
            sx1 = min(sw, WORK_SIZE - dx)
            sy0 = max(0, -dy)
            sy1 = min(sh, WORK_SIZE - dy)
            canvas[dy + sy0 : dy + sy1, dx + sx0 : dx + sx1] = sub_f[sy0:sy1, sx0:sx1]
            aligned[(r, c)] = _binarize_alpha(canvas, threshold=128)
    return aligned


def _erode_mask(mask: np.ndarray, radius: int) -> np.ndarray:
    """Pure-numpy binary erosion using box offsets."""
    h, w = mask.shape
    padded = np.pad(mask, radius, mode="constant", constant_values=False)
    out = np.ones((h, w), dtype=bool)
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            if dx * dx + dy * dy <= radius * radius:
                out &= padded[radius + dy : radius + dy + h, radius + dx : radius + dx + w]
    return out


def _reconstruct_body_base(aligned: dict[tuple[int, int], np.ndarray]) -> np.ndarray:
    stack = np.stack([aligned[k] for k in BASE_BODY_CELLS], axis=0)
    med = np.median(stack, axis=0).astype(np.uint8)
    body = _binarize_alpha(med, threshold=128)

    # Identify interior body region well away from outer outline and bottom crescent shading
    opaque = body[:, :, 3] >= 128
    interior = _erode_mask(opaque, radius=13)
    yy, xx = np.ogrid[:WORK_SIZE, :WORK_SIZE]
    face_cheek_zone = interior & (yy >= 108) & (yy <= 177) & (xx >= 35) & (xx <= 205)

    # Sample clean cream skin across the 10 base cells; where all 10 cells have blush, use smooth cream fill
    c_r = stack[:, :, :, 0]
    c_g = stack[:, :, :, 1]
    c_b = stack[:, :, :, 2]
    c_a = stack[:, :, :, 3]
    is_cream = (c_a >= 200) & (c_r >= 245) & (c_g >= 228) & (c_b >= 218) & ((c_r.astype(int) - c_b.astype(int)) <= 32)

    fy, fx = np.where(face_cheek_zone)
    for y, x in zip(fy.tolist(), fx.tolist()):
        cream_hits = is_cream[:, y, x]
        if np.any(cream_hits):
            body[y, x, :3] = np.median(stack[cream_hits, y, x, :3], axis=0).astype(np.uint8)
            body[y, x, 3] = 255
        else:
            body[y, x] = CREAM_FILL_RGBA

    # Scrub any residual non-cream specks inside the central eye/mouth zone (away from highlight & bottom shade)
    central_face = interior & (yy >= 115) & (yy <= 176) & (xx >= 48) & (xx <= 192)
    cy, cx = np.where(central_face)
    for y, x in zip(cy.tolist(), cx.tolist()):
        r, g, b, _ = body[y, x]
        if r < 245 or g < 226 or b < 216:
            body[y, x] = CREAM_FILL_RGBA

    return body


def _fill_enclosed_holes(mask: np.ndarray, x0: int, y0: int, x1: int, y1: int) -> np.ndarray:
    """Fill False pixels inside [y0:y1, x0:x1] unreachable from the box perimeter."""
    sub = mask[y0:y1, x0:x1]
    h, w = sub.shape
    visited = np.zeros((h, w), dtype=bool)
    q: deque[tuple[int, int]] = deque()

    for x in range(w):
        for y in (0, h - 1):
            if not sub[y, x] and not visited[y, x]:
                visited[y, x] = True
                q.append((y, x))
    for y in range(h):
        for x in (0, w - 1):
            if not sub[y, x] and not visited[y, x]:
                visited[y, x] = True
                q.append((y, x))

    while q:
        cy, cx = q.popleft()
        for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
            if 0 <= ny < h and 0 <= nx < w and not sub[ny, nx] and not visited[ny, nx]:
                visited[ny, nx] = True
                q.append((ny, nx))

    filled = mask.copy()
    filled[y0:y1, x0:x1] = ~visited
    return filled


def _filter_small_components(mask: np.ndarray, min_area: int) -> np.ndarray:
    h, w = mask.shape
    visited = np.zeros((h, w), dtype=bool)
    out = np.zeros((h, w), dtype=bool)
    ys, xs = np.where(mask)
    for sy, sx in zip(ys.tolist(), xs.tolist()):
        if visited[sy, sx]:
            continue
        comp: list[tuple[int, int]] = []
        q: deque[tuple[int, int]] = deque([(sy, sx)])
        visited[sy, sx] = True
        while q:
            cy, cx = q.popleft()
            comp.append((cy, cx))
            for ny in range(max(0, cy - 1), min(h, cy + 2)):
                for nx in range(max(0, cx - 1), min(w, cx + 2)):
                    if mask[ny, nx] and not visited[ny, nx]:
                        visited[ny, nx] = True
                        q.append((ny, nx))
        if len(comp) >= min_area:
            for py, px in comp:
                out[py, px] = True
    return out


def _extract_zone_diff(
    cell_rgba: np.ndarray,
    body_rgba: np.ndarray,
    boxes: Iterable[tuple[int, int, int, int]],
    diff_thresh: int,
    fill_holes: bool = False,
    min_area: int = 12,
    pixel_filter=None,
) -> np.ndarray:
    diff = np.abs(cell_rgba[:, :, :3].astype(int) - body_rgba[:, :, :3].astype(int)).max(axis=2)
    mask = np.zeros((WORK_SIZE, WORK_SIZE), dtype=bool)
    for x0, y0, x1, y1 in boxes:
        sub_cell_a = cell_rgba[y0:y1, x0:x1, 3] >= 128
        sub_body_a = body_rgba[y0:y1, x0:x1, 3] < 128
        sub_diff = diff[y0:y1, x0:x1] > diff_thresh
        zone_mask = sub_cell_a & (sub_body_a | sub_diff)
        if pixel_filter is not None:
            zone_mask &= pixel_filter(cell_rgba[y0:y1, x0:x1])
        mask[y0:y1, x0:x1] |= zone_mask

    if fill_holes:
        for x0, y0, x1, y1 in boxes:
            mask = _fill_enclosed_holes(mask, x0, y0, x1, y1)

    mask = _filter_small_components(mask, min_area=min_area)
    out = np.zeros((WORK_SIZE, WORK_SIZE, 4), dtype=np.uint8)
    out[mask] = cell_rgba[mask]
    out[mask, 3] = 255
    return out


def _extract_top_accessory(
    cell_rgba: np.ndarray,
    body_rgba: np.ndarray,
    box: tuple[int, int, int, int],
    min_area: int = 24,
) -> np.ndarray:
    x0, y0, x1, y1 = box
    diff = np.abs(cell_rgba[:, :, :3].astype(int) - body_rgba[:, :, :3].astype(int)).max(axis=2)
    mask = np.zeros((WORK_SIZE, WORK_SIZE), dtype=bool)

    ext = (cell_rgba[y0:y1, x0:x1, 3] >= 128) & (body_rgba[y0:y1, x0:x1, 3] < 128)
    overlap = (cell_rgba[y0:y1, x0:x1, 3] >= 128) & (body_rgba[y0:y1, x0:x1, 3] >= 128) & (diff[y0:y1, x0:x1] > 55)
    mask[y0:y1, x0:x1] = ext | overlap
    mask = _filter_small_components(mask, min_area=min_area)

    out = np.zeros((WORK_SIZE, WORK_SIZE, 4), dtype=np.uint8)
    out[mask] = cell_rgba[mask]
    out[mask, 3] = 255
    return out


def _downsample_nearest(rgba: np.ndarray) -> Image.Image:
    im = Image.fromarray(rgba, mode="RGBA")
    return im.resize((OUT_SIZE, OUT_SIZE), Image.Resampling.NEAREST)


def _recolor_body(body_img: Image.Image, base_rgb: tuple[int, int, int], shade_rgb: tuple[int, int, int], outline_rgb: tuple[int, int, int]) -> Image.Image:
    arr = np.array(body_img).copy()
    h = arr.shape[0]
    r = arr[:, :, 0].astype(int)
    g = arr[:, :, 1].astype(int)
    b = arr[:, :, 2].astype(int)
    a = arr[:, :, 3]
    opaque = a >= 128
    yy = np.arange(h)[:, None]

    is_outline = opaque & (r < 115) & (g < 115) & (b < 115)
    is_shadow = opaque & (~is_outline) & ((b - r) >= 14) & (r < 190)
    is_highlight = opaque & (~is_outline) & (~is_shadow) & (yy < h * 0.36) & (r >= 246) & (g >= 243) & (b >= 240)
    is_shade = opaque & (~is_outline) & (~is_shadow) & (~is_highlight) & ((r < 242) | (g < 218))
    is_fill = opaque & (~is_outline) & (~is_shadow) & (~is_highlight) & (~is_shade)

    arr[is_outline, :3] = outline_rgb
    arr[is_shade, :3] = shade_rgb
    arr[is_fill, :3] = base_rgb
    return Image.fromarray(arr, mode="RGBA")


def _make_checkerboard(w: int, h: int, cell: int = 8) -> Image.Image:
    yy, xx = np.ogrid[:h, :w]
    pat = ((yy // cell) + (xx // cell)) % 2 == 0
    bg = np.zeros((h, w, 4), dtype=np.uint8)
    bg[pat] = [235, 238, 244, 255]
    bg[~pat] = [212, 217, 226, 255]
    return Image.fromarray(bg, mode="RGBA")


def _build_preview(layers: dict[str, Image.Image], preview_path: Path) -> None:
    preview_path.parent.mkdir(parents=True, exist_ok=True)
    tile = 96
    pad = 14
    label_h = 20

    # Row 1: body-base + 7 recolored bodies (8 items)
    # Row 2: all 19 transparent overlay layers (split across 2 sub-rows of 10 + 9)
    # Row 3: 7 state-composited sample Wanzis
    overlay_names = [n for n in EXPECTED_LAYERS if n != "body-base.png"]
    cols = max(10, len(PALETTE_SWATCHES), len(STATE_SAMPLES))
    width = pad + cols * (tile + pad)
    row_h = tile + label_h + pad
    height = pad + 4 * row_h + 24

    canvas = Image.new("RGBA", (width, height), (247, 248, 251, 255))
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.load_default()

    # Row 0: bodies
    y0 = pad
    for idx, (pid, base_rgb, shade_rgb, outline_rgb) in enumerate(PALETTE_SWATCHES):
        x0 = pad + idx * (tile + pad)
        chk = _make_checkerboard(tile, tile)
        im = layers["body-base.png"] if pid == "cream" else _recolor_body(layers["body-base.png"], base_rgb, shade_rgb, outline_rgb)
        chk.alpha_composite(im)
        canvas.paste(chk, (x0, y0))
        lbl = "body-base" if pid == "cream" else f"body:{pid}"
        draw.text((x0 + 2, y0 + tile + 3), lbl, fill=(40, 44, 54, 255), font=font)

    # Row 1 & Row 2: overlay layers on checkerboard
    for idx, name in enumerate(overlay_names):
        sub_r = idx // 10
        sub_c = idx % 10
        x0 = pad + sub_c * (tile + pad)
        ry = pad + (1 + sub_r) * row_h
        chk = _make_checkerboard(tile, tile)
        chk.alpha_composite(layers[name])
        canvas.paste(chk, (x0, ry))
        short = name.replace(".png", "")
        draw.text((x0 + 2, ry + tile + 3), short[:14], fill=(40, 44, 54, 255), font=font)

    # Row 3: 7 state-composited sample Wanzis
    y3 = pad + 3 * row_h
    for idx, (state, eyes, mouth, blush, acc) in enumerate(STATE_SAMPLES):
        x0 = pad + idx * (tile + pad)
        _, base_rgb, shade_rgb, outline_rgb = PALETTE_SWATCHES[idx % len(PALETTE_SWATCHES)]
        chk = _make_checkerboard(tile, tile)
        comp = _recolor_body(layers["body-base.png"], base_rgb, shade_rgb, outline_rgb)
        if blush != "none":
            comp.alpha_composite(layers[f"blush-{blush}.png"])
        comp.alpha_composite(layers[f"eyes-{eyes}.png"])
        comp.alpha_composite(layers[f"mouth-{mouth}.png"])
        if acc != "none":
            comp.alpha_composite(layers[f"acc-{acc}.png"])
        chk.alpha_composite(comp)
        canvas.paste(chk, (x0, y3))
        draw.text((x0 + 2, y3 + tile + 3), state, fill=(40, 44, 54, 255), font=font)

    canvas.save(preview_path)


def extract_layers(source_path: Path, out_dir: Path, preview_path: Path | None = None) -> dict:
    src_rgba = np.array(Image.open(source_path).convert("RGBA"))
    aligned = _align_cells(src_rgba)
    body_work = _reconstruct_body_base(aligned)

    eye_boxes = [(66, 120, 106, 162), (134, 120, 174, 162)]
    mouth_boxes = [(103, 142, 137, 179)]
    blush_boxes = [(38, 144, 78, 178), (162, 144, 202, 178)]
    cookie_boxes = [(88, 165, 152, 218), (51, 176, 102, 217), (138, 176, 189, 217)]
    hand_boxes = [(51, 173, 98, 217), (142, 173, 189, 217)]

    dark_eye_filter = lambda sub: sub[:, :, 0] < 180
    pink_blush_filter = lambda sub: (sub[:, :, 0] > 205) & ((sub[:, :, 0].astype(int) - sub[:, :, 1].astype(int)) > 14)

    work_layers: dict[str, np.ndarray] = {
        "body-base.png": body_work,
        "eyes-round.png": _extract_zone_diff(aligned[(0, 0)], body_work, eye_boxes, diff_thresh=30, fill_holes=True, min_area=30, pixel_filter=dark_eye_filter),
        "eyes-squint.png": _extract_zone_diff(aligned[(0, 1)], body_work, eye_boxes, diff_thresh=30, fill_holes=False, min_area=30, pixel_filter=dark_eye_filter),
        "eyes-closed.png": _extract_zone_diff(aligned[(1, 3)], body_work, eye_boxes, diff_thresh=30, fill_holes=False, min_area=30, pixel_filter=dark_eye_filter),
        "eyes-half.png": _extract_zone_diff(aligned[(2, 2)], body_work, eye_boxes, diff_thresh=30, fill_holes=False, min_area=30, pixel_filter=dark_eye_filter),
        "eyes-wink.png": _extract_zone_diff(aligned[(1, 1)], body_work, eye_boxes, diff_thresh=30, fill_holes=True, min_area=30, pixel_filter=dark_eye_filter),
        "mouth-omega.png": _extract_zone_diff(aligned[(0, 0)], body_work, mouth_boxes, diff_thresh=28, fill_holes=False, min_area=12),
        "mouth-smile.png": _extract_zone_diff(aligned[(1, 1)], body_work, mouth_boxes, diff_thresh=28, fill_holes=False, min_area=12),
        "mouth-open.png": _extract_zone_diff(aligned[(0, 2)], body_work, mouth_boxes, diff_thresh=28, fill_holes=True, min_area=12),
        "mouth-frown.png": _extract_zone_diff(aligned[(0, 3)], body_work, mouth_boxes, diff_thresh=28, fill_holes=False, min_area=12),
        "mouth-flat.png": _extract_zone_diff(aligned[(1, 3)], body_work, mouth_boxes, diff_thresh=28, fill_holes=False, min_area=12),
        "mouth-sleep.png": _extract_zone_diff(aligned[(2, 0)], body_work, mouth_boxes, diff_thresh=28, fill_holes=True, min_area=12),
        "blush-round.png": _extract_zone_diff(aligned[(0, 0)], body_work, blush_boxes, diff_thresh=15, fill_holes=False, min_area=20, pixel_filter=pink_blush_filter),
        "blush-slash.png": _extract_zone_diff(aligned[(1, 3)], body_work, blush_boxes, diff_thresh=15, fill_holes=False, min_area=20, pixel_filter=pink_blush_filter),
        "acc-question.png": _extract_top_accessory(aligned[(0, 3)], body_work, (158, 5, 225, 66), min_area=24),
        "acc-anger.png": _extract_top_accessory(aligned[(1, 0)], body_work, (170, 45, 220, 102), min_area=24),
        "acc-sparkle.png": _extract_top_accessory(aligned[(1, 2)], body_work, (8, 30, 76, 112), min_area=24),
        "acc-zzz.png": _extract_top_accessory(aligned[(2, 0)], body_work, (155, 42, 222, 96), min_area=24),
        "acc-cookie.png": _extract_zone_diff(aligned[(2, 1)], body_work, cookie_boxes, diff_thresh=28, fill_holes=True, min_area=40),
        "acc-hands.png": _extract_zone_diff(aligned[(2, 3)], body_work, hand_boxes, diff_thresh=28, fill_holes=True, min_area=40),
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    out_images: dict[str, Image.Image] = {}
    layer_meta: dict[str, dict] = {}

    for name in EXPECTED_LAYERS:
        img = _downsample_nearest(work_layers[name])
        img.save(out_dir / name)
        out_images[name] = img
        arr = np.array(img)
        opaque_count = int(np.sum(arr[:, :, 3] > 0))
        ys, xs = np.where(arr[:, :, 3] > 0)
        bbox = (
            [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]
            if opaque_count > 0
            else [0, 0, 0, 0]
        )
        layer_meta[name] = {
            "path": name,
            "width": OUT_SIZE,
            "height": OUT_SIZE,
            "opaquePixels": opaque_count,
            "coverageRatio": round(opaque_count / float(OUT_SIZE * OUT_SIZE), 4),
            "bbox": bbox,
        }

    manifest = {
        "version": 1,
        "canvas": {"width": OUT_SIZE, "height": OUT_SIZE, "workingSize": WORK_SIZE, "downsample": "NEAREST"},
        "grid": {"rows": 3, "cols": 4},
        "layers": layer_meta,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    if preview_path is not None:
        _build_preview(out_images, preview_path)

    return manifest


def verify_layers(out_dir: Path) -> None:
    manifest_path = out_dir / "manifest.json"
    if not manifest_path.is_file():
        raise AssertionError(f"Missing manifest.json at {manifest_path}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    dims = manifest.get("canvas", {})
    w, h = dims.get("width"), dims.get("height")
    if not isinstance(w, int) or not isinstance(h, int) or w <= 0 or h <= 0:
        raise AssertionError(f"Invalid manifest canvas dimensions: {dims}")

    for name in EXPECTED_LAYERS:
        png_path = out_dir / name
        if not png_path.is_file():
            raise AssertionError(f"Missing layer PNG: {png_path}")
        im = Image.open(png_path)
        if im.mode != "RGBA":
            raise AssertionError(f"Layer {name} mode is {im.mode}, expected RGBA")
        if im.size != (w, h):
            raise AssertionError(f"Layer {name} size {im.size} != expected {(w, h)}")
        arr = np.array(im)
        alpha = arr[:, :, 3]
        opaque = int(np.sum(alpha > 0))
        if opaque == 0:
            raise AssertionError(f"Layer {name} has zero opaque pixels")
        partial = int(np.sum((alpha > 0) & (alpha < 255)))
        if partial > 0:
            raise AssertionError(f"Layer {name} has {partial} anti-aliased partial-alpha pixels")

    # Verify body-base.png crisp outline, transparent corners, and spotless faceless interior
    body = np.array(Image.open(out_dir / "body-base.png"))
    for cy, cx in ((0, 0), (0, w - 1), (h - 1, 0), (h - 1, w - 1)):
        if body[cy, cx, 3] != 0:
            raise AssertionError(f"body-base.png corner ({cx},{cy}) is not transparent")

    # Check dark outline exists
    dark_outline = (body[:, :, 3] == 255) & (body[:, :, 0] < 100) & (body[:, :, 1] < 100) & (body[:, :, 2] < 100)
    if int(np.sum(dark_outline)) < 50:
        raise AssertionError("body-base.png missing crisp dark pixel outline")

    # Check central face rectangle has zero dark eyes/mouth or pink blush baked in
    y0 = int(round(h * 0.48))
    y1 = int(round(h * 0.72))
    x0 = int(round(w * 0.24))
    x1 = int(round(w * 0.76))
    face_patch = body[y0:y1, x0:x1]
    if np.any(face_patch[:, :, 3] != 255):
        raise AssertionError("body-base.png face interior has unexpected transparency")
    if np.any(face_patch[:, :, 0] < 230) or np.any(face_patch[:, :, 1] < 218):
        raise AssertionError("body-base.png central face interior contains residual dark/blush pixels")


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract and verify Wanzi 4x3 pixel layers.")
    parser.add_argument("--source", type=Path, default=None, help="Input 4x3 RGBA sprite sheet PNG")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_DIR, help="Output directory for PNG layers and manifest.json")
    parser.add_argument("--preview", type=Path, default=None, help="Optional inspection preview sheet PNG path")
    parser.add_argument("--verify", action="store_true", help="Verify extracted PNGs and manifest.json")
    args = parser.parse_args()

    if args.source is not None:
        extract_layers(args.source, args.out, preview_path=args.preview)
    elif not args.verify:
        default_src = Path(DEFAULT_SOURCE)
        if not default_src.is_file():
            parser.error("--source is required when default sprite sheet is not present")
        extract_layers(default_src, args.out, preview_path=args.preview)

    if args.verify:
        verify_layers(args.out)
        print(f"Verified {len(EXPECTED_LAYERS)} Wanzi layers + manifest.json in {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
