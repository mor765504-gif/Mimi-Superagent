#!/usr/bin/env python3
"""Verify paired public release layout, privacy boundaries, or source provenance."""
import argparse
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]

FORBIDDEN_PUBLIC_PATHS = (
    "backend/attendance",
    "backend/sre",
    "backend/ops",
    "backend/infra",
    "backend/finance",
    "backend/vps",
    "backend/bridge",
    "backend/deploy/org_sync",
    "backend/deploy/systemd",
    "backend/deploy/caddy",
    "backend/deploy/gha",
    "backend/docs/SERVER_STATE.md",
    "backend/docs/reports",
    "backend/docs/plans",
    "backend/docs/evidence",
    "backend/docs/history",
    "deliveries",
)


def git(*args):
    return subprocess.check_output(["git", "-C", str(ROOT), *args], text=True).strip()


def check_public_privacy_boundaries():
    violations = [p for p in FORBIDDEN_PUBLIC_PATHS if (ROOT / p).exists()]
    if violations:
        raise SystemExit("FAIL: forbidden private paths present in public tree: " + ", ".join(violations))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exact", action="store_true", help="Also require current subtrees to match the initial import")
    args = parser.parse_args()
    check_public_privacy_boundaries()

    lock_path = ROOT / "sources.lock.json"
    if not lock_path.is_file():
        layout_path = ROOT / "release-layout.json"
        expected = {"format_version": 1, "layout": "paired",
                    "path_mapping": {"backend": "backend", "frontend": "frontend", "mac": "mac"}}
        if not layout_path.is_file() or json.loads(layout_path.read_text()) != expected:
            raise SystemExit("FAIL: missing sources.lock.json and invalid release-layout.json")
        for req in ("backend/core/assisthub_core", "frontend/package.json", "mac/Mimi.swift"):
            if not (ROOT / req).exists():
                raise SystemExit("FAIL: required product path missing: " + req)
        print(json.dumps({"status": "PASS", "scope": "sanitized_public_release_layout",
                          "head": git("rev-parse", "HEAD"),
                          "path_mapping": expected["path_mapping"],
                          "privacy_boundary_check": "PASS"}, indent=2))
        return

    lock = json.loads(lock_path.read_text())
    imported = lock["migration"]["import_commit"]
    parents = git("show", "-s", "--format=%P", imported).split()
    expected = [lock["sources"][name]["ref"] for name in ("backend", "frontend")]
    if parents != expected:
        raise SystemExit("FAIL: import parents do not match source lock")
    git("merge-base", "--is-ancestor", imported, "HEAD")
    result = {}
    for name, source in lock["sources"].items():
        git("merge-base", "--is-ancestor", source["ref"], "HEAD")
        if git("rev-parse", source["ref"] + "^{tree}") != source["tree"]:
            raise SystemExit("FAIL: source tree mismatch: " + name)
        if git("rev-parse", imported + ":" + name) != source["tree"]:
            raise SystemExit("FAIL: import tree mismatch: " + name)
        exact = git("rev-parse", "HEAD:" + name) == source["tree"]
        if args.exact and not exact:
            raise SystemExit("FAIL: current subtree differs from import: " + name)
        result[name] = {"history_reachable": True, "import_tree_exact": True,
                        "current_tree_matches_import": exact}
    git("rev-list", "--objects", "--missing=error", imported)
    print(json.dumps({"status": "PASS", "import_commit": imported, "sources": result}, indent=2))


if __name__ == "__main__":
    main()
