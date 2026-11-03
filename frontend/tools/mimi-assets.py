#!/usr/bin/env python3
"""Deterministic PNG derivatives; requires Pillow (validated with 13.0.0).

Usage: python frontend/tools/mimi-assets.py --source-root PATH
Use --body-source PATH for the decoded inherited MIMI_BODY PNG after the shell
has replaced its data URI. Original inputs are opened read-only. No quantization,
cropping, color adjustment, generated artwork, or external services are used.
"""

import argparse
import base64
import hashlib
import io
import json
from pathlib import Path
import re
import zlib

from PIL import Image, __version__ as pillow_version


FRONTEND = Path(__file__).resolve().parents[1]
ROLES = (
    ("default", "默认秘秘", "Default Mimi", "Default mascot and introductory assistant", "02_表情/01_默认.png", 512),
    ("law", "法务顾问", "Legal advisor", "Legal role avatar", "05_新造型/法务顾问.png", 256),
    ("sec", "网络安全员", "Security specialist", "Security role avatar", "05_新造型/网络安全员.png", 256),
)
EXISTING = (
    ("search", "检索员", "Search", "Search role avatar"),
    ("lit", "文献员", "Literature", "Literature role avatar"),
    ("fix", "巡检员", "Maintenance", "Maintenance role avatar"),
    ("finance", "财务", "Finance", "Finance role avatar"),
    ("report", "研究员", "Research", "Research role avatar"),
    ("workshop", "工坊", "Workshop", "Workshop role avatar"),
)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def decoded(data):
    with Image.open(io.BytesIO(data)) as original:
        return original.convert("RGBA")


def encode(data, limit=None):
    image = decoded(data)
    if limit:
        image.thumbnail((limit, limit), Image.Resampling.LANCZOS)
    # Fresh pixels intentionally discard EXIF, XMP, profiles and ancillary info.
    clean = Image.frombytes("RGBA", image.size, image.tobytes())
    buffer = io.BytesIO()
    clean.save(buffer, format="PNG", optimize=True, compress_level=9)
    return buffer.getvalue()


def record(role, zh, en, usage, output, source, conversion):
    image = decoded(output)
    return {
        "id": role,
        "name": {"zh": zh, "en": en},
        "usage": usage,
        "file": role + ".png",
        "width": image.width,
        "height": image.height,
        "mode": "RGBA",
        "alpha_extrema": list(image.getchannel("A").getextrema()),
        "bytes": len(output),
        "sha256": digest(output),
        "source": source,
        "conversion": conversion,
    }


def source_record(kind, filename, data):
    image = decoded(data)
    return {"kind": kind, "filename": filename, "sha256": digest(data),
            "bytes": len(data), "width": image.width, "height": image.height}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--prototype", type=Path, default=FRONTEND / "web/shell/prototype.js")
    parser.add_argument("--body-source", type=Path)
    args = parser.parse_args()
    destination = FRONTEND / "web/assets/mimi"
    # Gather all inputs before writing anything (shell may already use an URL).
    inputs = [(spec, (args.source_root / spec[4]).read_bytes()) for spec in ROLES]
    if args.body_source:
        body = args.body_source.read_bytes()
    else:
        match = re.search(r"const MIMI_BODY=['\"]data:image/png;base64,([A-Za-z0-9+/=]+)['\"]", args.prototype.read_text())
        if not match:
            parser.error("MIMI_BODY data URI missing; provide the inherited decoded PNG using --body-source")
        body = base64.b64decode(match[1], validate=True)
    records = []
    conversion = {"operation": "resize-and-strip-metadata", "resample": "LANCZOS",
                  "preserve_aspect_ratio": True, "upscale": False, "mode": "RGBA",
                  "metadata": "none", "format": "PNG", "optimize": True,
                  "compress_level": 9, "quantize": False}
    for (role, zh, en, usage, filename, limit), data in inputs:
        output = encode(data, limit)
        (destination / (role + ".png")).write_bytes(output)
        records.append(record(role, zh, en, usage, output,
                              source_record("provided-material", filename, data),
                              {**conversion, "max_longest_side": limit}))
    output = encode(body)
    assert decoded(output).size == decoded(body).size
    assert decoded(output).tobytes() == decoded(body).tobytes()
    (destination / "body.png").write_bytes(output)
    records.append(record("body", "秘秘身体", "Mimi body", "Inherited SVG mascot body texture", output,
                          source_record("inherited-data-uri", "web/shell/prototype.js#MIMI_BODY", body),
                          {**conversion, "operation": "strip-metadata", "resample": None,
                           "max_longest_side": None, "pixel_identity_verified": True}))
    for role, zh, en, usage in EXISTING:
        data = (destination / (role + ".png")).read_bytes()
        records.append(record(role, zh, en, usage, data,
                              source_record("existing-ui", role + ".png", data),
                              {"operation": "unchanged", "original_material_mapping": "unknown"}))
    manifest = {"schema_version": 1, "hash_algorithm": "sha256",
                "generator": {"file": "tools/mimi-assets.py", "pillow": pillow_version,
                              "zlib": zlib.ZLIB_RUNTIME_VERSION},
                "assets": records}
    (destination / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    for asset in records:
        print(f"{asset['file']}: {asset['width']}x{asset['height']}, {asset['bytes']} bytes")


if __name__ == "__main__":
    main()
