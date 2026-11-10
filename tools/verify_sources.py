#!/usr/bin/env python3
"""Verify the original two-parent import and reachable source history."""
import argparse
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def git(*args):
    return subprocess.check_output(["git", "-C", str(ROOT), *args], text=True).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exact", action="store_true", help="Also require current subtrees to match the initial import")
    args = parser.parse_args()
    lock = json.loads((ROOT / "sources.lock.json").read_text())
    if "canonical" in lock:
        import runpy
        backend = runpy.run_path(str(ROOT / "tools/superagent.py"))["backend_root"](ROOT)
        if not (backend / "core/assisthub_core").is_dir() or not (ROOT / "frontend/package.json").is_file():
            raise SystemExit("FAIL: canonical product inputs missing")
        if args.exact:
            raise SystemExit("FAIL: --exact compares the historical paired import only")
        for source in lock["sources"].values():
            if git("rev-parse", source["ref"] + "^{tree}") != source["tree"]:
                raise SystemExit("FAIL: historical source tree mismatch")
        print(json.dumps({"status": "PASS", "scope": "canonical_layout_and_historical_objects",
                          "source_sha": git("rev-parse", "HEAD"),
                          "path_mapping": lock["canonical"]["path_mapping"],
                          "historical_import_pins": lock["sources"],
                          "working_tree_acceptance": False}, indent=2))
        return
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
