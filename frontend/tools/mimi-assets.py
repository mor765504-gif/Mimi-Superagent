#!/usr/bin/env python3
"""Validate canonical pixel Wanzi assets and optionally refresh legacy URL aliases.

The seven images are copied without resampling from the pinned iOS candidate
recorded in the manifest. Legacy 3D or costume inputs are unsupported.
"""
import argparse
import hashlib
import json
from pathlib import Path

ASSETS = Path(__file__).resolve().parents[1] / "web/assets/mimi"

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sync", action="store_true", help="refresh aliases from canonical images")
    args = parser.parse_args()
    manifest = json.loads((ASSETS / "manifest.json").read_text())
    canonical = set()
    for record in manifest["assets"]:
        path = ASSETS / record["file"]
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != record["sha256"] or len(raw) != record["bytes"]:
            raise SystemExit(f"Canonical pixel asset mismatch: {path.name}")
        canonical.add(path.name)
    allowed = set(canonical)
    for alias, target in manifest["compatibility_aliases"].items():
        if target not in canonical:
            raise SystemExit(f"Unknown canonical target: {target}")
        path = ASSETS / alias
        raw = (ASSETS / target).read_bytes()
        if args.sync:
            path.write_bytes(raw)
        if path.read_bytes() != raw:
            raise SystemExit(f"Pixel alias mismatch: {alias}")
        allowed.add(alias)
    unexpected = {p.name for p in ASSETS.glob("*.png")} - allowed
    if unexpected:
        raise SystemExit(f"Unapproved character PNGs: {sorted(unexpected)}")
    print("Canonical pixel Wanzi and compatibility aliases verified.")

if __name__ == "__main__":
    main()
