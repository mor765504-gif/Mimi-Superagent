"""Functional migration tests using local repositories; no network is needed."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


IMPORTER = Path(__file__).resolve().parents[1] / "tools/superagent/import_sources.py"


class ImportSourcesTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        self.backend = self.make_source("backend")
        self.frontend = self.make_source("frontend")
        self.template = self.root / "template"
        self.template.mkdir()
        (self.template / "README.md").write_text("# Mimi Superagent\n", encoding="utf-8")
        (self.template / ".gitignore").write_text("ignored.txt\n", encoding="utf-8")
        (self.template / "ignored.txt").write_text("scaffold must still be preserved\n", encoding="utf-8")
        self.destination = self.root / "Mimi-Superagent"

    def git(self, directory, *args):
        return subprocess.run(
            ["git", "-C", str(directory), *args], check=True, capture_output=True,
            text=True, env=self.env,
        ).stdout.strip()

    def make_source(self, name):
        source = self.root / name
        source.mkdir()
        self.git(source, "init", "-q")
        self.git(source, "config", "user.name", "Migration test")
        self.git(source, "config", "user.email", "test@noreply.invalid")
        (source / "history-only.txt").write_text(name + " historical evidence\n", encoding="utf-8")
        self.git(source, "add", "--all")
        self.git(source, "commit", "-qm", "historical evidence")
        ancestor = self.git(source, "rev-parse", "HEAD")
        (source / "history-only.txt").unlink()
        (source / "run.sh").write_text("#!/bin/sh\nprintf '%s\\n' " + name + "\n", encoding="utf-8")
        (source / "run.sh").chmod(0o755)
        (source / "payload.bin").write_bytes(b"\x00\xff" + name.encode())
        (source / ".source-evidence").write_text(name + " evidence\n", encoding="utf-8")
        (source / "run-link").symlink_to("run.sh")
        self.git(source, "add", "--all")
        self.git(source, "commit", "-qm", "current source")
        return {"path": source, "ref": self.git(source, "rev-parse", "HEAD"), "ancestor": ancestor,
                "tree": self.git(source, "rev-parse", "HEAD^{tree}")}

    def run_import(self, *extra):
        return subprocess.run(
            [sys.executable, str(IMPORTER), "--destination", str(self.destination),
             "--backend-url", str(self.backend["path"]), "--backend-ref", self.backend["ref"],
             "--frontend-url", str(self.frontend["path"]), "--frontend-ref", self.frontend["ref"],
             "--template-dir", str(self.template), *extra],
            capture_output=True, text=True, env=self.env,
        )

    def test_import_preserves_both_histories_exact_trees_and_file_modes(self):
        result = self.run_import()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.git(self.destination, "symbolic-ref", "--short", "HEAD"), "main")
        self.assertEqual(self.git(self.destination, "show", "-s", "--format=%P", "HEAD").split(),
                         [self.backend["ref"], self.frontend["ref"]])
        lock = json.loads((self.destination / "sources.lock.json").read_text(encoding="utf-8"))
        for name, source in (("backend", self.backend), ("frontend", self.frontend)):
            self.assertEqual(self.git(self.destination, "rev-parse", "HEAD:" + name), source["tree"])
            self.git(self.destination, "merge-base", "--is-ancestor", source["ancestor"], "HEAD")
            self.assertEqual(self.git(self.destination, "show", source["ancestor"] + ":history-only.txt"),
                             name + " historical evidence")
            self.assertEqual((self.destination / name / "payload.bin").read_bytes(), b"\x00\xff" + name.encode())
            self.assertTrue((self.destination / name / "run.sh").stat().st_mode & 0o111)
            self.assertTrue((self.destination / name / "run-link").is_symlink())
            self.assertEqual(os.readlink(self.destination / name / "run-link"), "run.sh")
            self.assertEqual(lock["sources"][name],
                             {"repo": str(source["path"]), "ref": source["ref"], "tree": source["tree"]})
            self.assertEqual(self.git(source["path"], "rev-parse", "HEAD"), source["ref"])
        self.assertEqual(self.git(self.destination, "show", "HEAD:README.md"), "# Mimi Superagent")
        self.assertEqual(self.git(self.destination, "show", "HEAD:ignored.txt"), "scaffold must still be preserved")
        self.assertEqual(self.git(self.destination, "status", "--porcelain"), "")
        self.assertEqual(self.git(self.destination, "remote"), "")
        self.assertEqual(self.git(self.destination, "rev-parse", "--is-shallow-repository"), "false")
        self.git(self.destination, "fsck", "--full", "--no-dangling")

    def test_existing_nonempty_destination_is_rejected_without_modification(self):
        self.destination.mkdir()
        marker = self.destination / "keep.txt"
        marker.write_bytes(b"user data\x00")
        result = self.run_import()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not empty", result.stderr.lower())
        self.assertEqual(marker.read_bytes(), b"user data\x00")
        self.assertEqual(list(self.destination.iterdir()), [marker])

    def test_invalid_ref_keeps_diagnostics_without_completed_main_or_lock(self):
        result = self.run_import("--frontend-ref", "0" * 40)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue((self.destination / ".git").is_dir())
        self.assertFalse((self.destination / "sources.lock.json").exists())
        check = subprocess.run(["git", "-C", str(self.destination), "rev-parse", "--verify", "refs/heads/main"],
                               capture_output=True, text=True, env=self.env)
        self.assertNotEqual(check.returncode, 0)
        self.assertIn("failed", result.stderr.lower())
        self.git(self.destination, "cat-file", "-e", self.backend["ref"])

    def test_existing_empty_destination_is_supported(self):
        self.destination.mkdir()
        result = self.run_import()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.git(self.destination, "show", "HEAD:README.md"), "# Mimi Superagent")

    def test_template_cannot_replace_source_directory(self):
        (self.template / "backend").mkdir()
        (self.template / "backend" / "injected.txt").write_text("collision", encoding="utf-8")
        result = self.run_import()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("reserved", result.stderr.lower())
        self.assertFalse((self.destination / "backend" / "injected.txt").exists())
        self.assertFalse((self.destination / "sources.lock.json").exists())

    def test_inherited_git_paths_cannot_redirect_writes_to_a_source(self):
        before_index = (self.backend["path"] / ".git" / "index").read_bytes()
        before_config = (self.backend["path"] / ".git" / "config").read_bytes()
        self.env.update(GIT_DIR=str(self.backend["path"] / ".git"),
                        GIT_WORK_TREE=str(self.backend["path"]),
                        GIT_INDEX_FILE=str(self.backend["path"] / ".git" / "index"))
        result = self.run_import()
        for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
            self.env.pop(key)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.backend["path"] / ".git" / "index").read_bytes(), before_index)
        self.assertEqual((self.backend["path"] / ".git" / "config").read_bytes(), before_config)
        self.assertEqual(self.git(self.backend["path"], "rev-parse", "HEAD"), self.backend["ref"])
        self.assertEqual(self.git(self.destination, "rev-parse", "HEAD:backend"), self.backend["tree"])

    def test_template_python_caches_are_omitted_but_source_files_are_preserved(self):
        cache = self.template / "tools" / "__pycache__"
        cache.mkdir(parents=True)
        (cache / "helper.cpython-311.pyc").write_bytes(b"temporary cache")
        (self.template / "tools" / "helper.py").write_text("pass\n", encoding="utf-8")
        (self.template / "stale.pyc").write_bytes(b"stale bytecode")
        (self.template / "stale.pyo").write_bytes(b"stale bytecode")
        result = self.run_import()
        self.assertEqual(result.returncode, 0, result.stderr)
        tracked = self.git(self.destination, "ls-files").splitlines()
        self.assertNotIn("tools/__pycache__/helper.cpython-311.pyc", tracked)
        self.assertNotIn("stale.pyc", tracked)
        self.assertNotIn("stale.pyo", tracked)
        self.assertFalse((self.destination / "tools" / "__pycache__").exists())
        self.assertIn("tools/helper.py", tracked)
        self.assertEqual(self.git(self.destination, "rev-parse", "HEAD:backend"), self.backend["tree"])

    def test_environment_identity_does_not_override_the_local_migration_identity(self):
        self.env.update(GIT_AUTHOR_NAME="Unrelated author", GIT_AUTHOR_EMAIL="unrelated@example.invalid",
                        GIT_COMMITTER_NAME="Unrelated committer", GIT_COMMITTER_EMAIL="other@example.invalid")
        result = self.run_import()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.git(self.destination, "show", "-s", "--format=%an%n%ae%n%cn%n%ce", "HEAD"),
                         "Mimi Superagent migration\nnoreply@invalid\nMimi Superagent migration\nnoreply@invalid")


if __name__ == "__main__":
    unittest.main()
