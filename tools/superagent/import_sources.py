#!/usr/bin/env python3
"""Create a fresh Mimi Superagent repository with both source histories intact.

Only the destination is modified. Source repositories are fetched, never pushed
or merged in place. Run with --help for pinned defaults and local fixture options.
An interrupted or failed import is deliberately retained for inspection; retry
into another empty directory instead of overwriting it.
"""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys


DEFAULT_BACKEND_URL = "https://github.com/mor765504-gif/assisthub.git"
DEFAULT_BACKEND_REF = "90d1adc2e885c0a6f62f27a57f31347ccaca0320"
DEFAULT_FRONTEND_URL = "https://github.com/mor765504-gif/mimi-ui-integration-lab.git"
DEFAULT_FRONTEND_REF = "bb351475eec57a0c4b0c72c74ff41acf2cf87722"
MIGRATION_NAME = "Mimi Superagent migration"
MIGRATION_EMAIL = "noreply@invalid"
RESERVED_NAMES = {".git", "backend", "frontend", "sources.lock.json"}
REPOSITORY_ENVIRONMENT = {
    "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE",
    "GIT_SHALLOW_FILE", "GIT_PREFIX", "GIT_GRAFT_FILE", "GIT_REPLACE_REF_BASE",
}


class ImportFailure(Exception):
    """An import that cannot safely be completed."""


def git(destination, *arguments, input_text=None):
    """Run Git without a shell, leaving fetched objects available on failure."""
    environment = {key: value for key, value in os.environ.items()
                   if key not in REPOSITORY_ENVIRONMENT}
    environment["GIT_TERMINAL_PROMPT"] = "0"
    environment.update(GIT_AUTHOR_NAME=MIGRATION_NAME, GIT_AUTHOR_EMAIL=MIGRATION_EMAIL,
                       GIT_COMMITTER_NAME=MIGRATION_NAME, GIT_COMMITTER_EMAIL=MIGRATION_EMAIL)
    result = subprocess.run(
        ["git", "-C", str(destination), "-c", "commit.gpgsign=false", *arguments],
        input=input_text, capture_output=True, text=True,
        env=environment,
    )
    if result.returncode:
        operation = arguments[0] if arguments else "command"
        raise ImportFailure(f"git {operation} failed: {result.stderr.strip() or result.stdout.strip()}")
    return result.stdout.strip()


def validate_template(template):
    if not template.is_dir():
        raise ImportFailure(f"Template directory does not exist: {template}")
    if not any(template.iterdir()):
        raise ImportFailure(f"Template directory is empty: {template}")
    for entry in template.iterdir():
        if entry.name in RESERVED_NAMES:
            raise ImportFailure(f"Template uses reserved root path: {entry.name}")
    for entry in template.rglob(".git"):
        raise ImportFailure(f"Template contains reserved Git metadata: {entry.relative_to(template)}")


def prepare_destination(destination):
    if destination.is_symlink():
        raise ImportFailure(f"Destination must not be a symbolic link: {destination}")
    if destination.exists():
        if not destination.is_dir():
            raise ImportFailure(f"Destination is not a directory: {destination}")
        if any(destination.iterdir()):
            raise ImportFailure(f"Destination is not empty; nothing was changed: {destination}")
    else:
        destination.mkdir(parents=True)
    git(destination, "init", "--quiet", "--initial-branch=main")
    # Local-only identity; neither reads nor changes the user's global identity.
    git(destination, "config", "--local", "user.name", MIGRATION_NAME)
    git(destination, "config", "--local", "user.email", MIGRATION_EMAIL)


def fetch_source(destination, name, repository, reference):
    # No --depth, --filter, or shallow clone: all ancestors must remain reachable.
    git(destination, "fetch", "--no-tags", repository, reference)
    commit = git(destination, "rev-parse", "FETCH_HEAD^{commit}")
    if commit != reference.lower():
        raise ImportFailure(f"Fetched {name} commit does not match its pinned reference")
    if git(destination, "rev-parse", "--is-shallow-repository") != "false":
        raise ImportFailure(f"Source {name} has incomplete history; shallow imports are unsupported")
    tree = git(destination, "rev-parse", f"{commit}^{{tree}}")
    # Traverse objects before completion so missing history fails the import.
    git(destination, "rev-list", "--objects", "--missing=error", commit)
    return {"repo": repository, "ref": commit, "tree": tree}


def copy_template(template, destination):
    ignore_caches = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo")
    ignored_root = ignore_caches(str(template), [entry.name for entry in template.iterdir()])
    for entry in template.iterdir():
        if entry.name in ignored_root:
            continue
        target = destination / entry.name
        if target.exists() or target.is_symlink():
            raise ImportFailure(f"Refusing to overwrite destination path: {target}")
        if entry.is_symlink():
            target.symlink_to(os.readlink(entry), target_is_directory=entry.is_dir())
        elif entry.is_dir():
            shutil.copytree(entry, target, symlinks=True, ignore=ignore_caches)
        else:
            shutil.copy2(entry, target)
        # Force-add only scaffold paths: source files already came from read-tree.
        # This preserves template files even when its own .gitignore matches them.
        git(destination, "add", "--force", "--", entry.name)


def import_sources(args):
    destination = args.destination.expanduser().absolute()
    template = args.template_dir.expanduser().resolve()
    validate_template(template)
    for name in ("backend", "frontend"):
        reference = getattr(args, name + "_ref")
        if not re.fullmatch(r"[0-9a-fA-F]{40}", reference):
            raise ImportFailure(f"{name} reference must be a full 40-character commit SHA")
    prepare_destination(destination)
    sources = {}
    for name in ("backend", "frontend"):
        sources[name] = fetch_source(destination, name, getattr(args, name + "_url"),
                                     getattr(args, name + "_ref"))
    if sources["backend"]["ref"] == sources["frontend"]["ref"]:
        raise ImportFailure("Two distinct source commits are required for the two-parent import")
    git(destination, "read-tree", "--empty")
    for name, source in sources.items():
        git(destination, "read-tree", f"--prefix={name}/", "-u", source["ref"])
    copy_template(template, destination)
    lock_path = destination / "sources.lock.json"
    with lock_path.open("x", encoding="utf-8") as lock_file:
        json.dump({"format_version": 1, "sources": sources}, lock_file, indent=2, sort_keys=True)
        lock_file.write("\n")
    git(destination, "add", "--force", "--", "sources.lock.json")
    root_tree = git(destination, "write-tree")
    for name, source in sources.items():
        if git(destination, "rev-parse", f"{root_tree}:{name}") != source["tree"]:
            raise ImportFailure(f"Imported {name} tree differs from its source")
    commit = git(destination, "commit-tree", root_tree,
                 "-p", sources["backend"]["ref"], "-p", sources["frontend"]["ref"],
                 input_text="Import pinned backend and frontend histories into Mimi Superagent\n")
    git(destination, "fsck", "--full", "--no-dangling", commit)
    # Publishing main is the final mutation and the successful-import marker.
    git(destination, "update-ref", "refs/heads/main", commit, "0" * 40)
    print(f"Created Mimi Superagent at {destination}\nmain: {commit}")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", required=True, type=Path,
                        help="New or empty directory for the independent repository")
    parser.add_argument("--backend-url", default=DEFAULT_BACKEND_URL)
    parser.add_argument("--backend-ref", default=DEFAULT_BACKEND_REF, help="Full pinned commit SHA")
    parser.add_argument("--frontend-url", default=DEFAULT_FRONTEND_URL)
    parser.add_argument("--frontend-ref", default=DEFAULT_FRONTEND_REF, help="Full pinned commit SHA")
    parser.add_argument("--template-dir", type=Path, default=Path(__file__).resolve().parent / "template",
                        help="Root scaffold directory (defaults to the bundled template)")
    args = parser.parse_args(argv)
    try:
        return import_sources(args)
    except (ImportFailure, OSError) as error:
        print(f"Import failed: {error}\nNo source repository was modified. "
              "Any destination data has been retained for inspection.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
