"""Linked-worktree metadata regressions; all Git mutations stay in private scratch."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch


_spec = importlib.util.spec_from_file_location(
    "_v18_pair_fixture", Path(__file__).with_name("test_v17m_w11_release_ci.py")
)
_fixture = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_fixture)
audit = _fixture.audit


class TestPairedWorktreeMetadata(unittest.TestCase):
    def setUp(self):
        self.fixture = _fixture.TestV17MW11PairedRepoVerifier()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.base = self.fixture.base
        self.src = self.fixture.src
        self.paired = self.fixture.paired
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)

    def git(self, root, *args):
        return subprocess.run(
            ["git", "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false",
             "-c", "user.name=Scratch Test", "-c", "user.email=scratch@example.invalid",
             "-C", str(root), *args], env=self.env, check=True,
            capture_output=True, text=True, timeout=20,
        ).stdout.strip()

    def link(self, root, name):
        self.git(root, "init", "--template=")
        self.git(root, "add", ".")
        self.git(root, "commit", "-m", "Isolated verifier regression")
        linked = self.base / name
        self.git(root, "worktree", "add", "--detach", str(linked), "HEAD")
        return linked

    def verify(self, source=None, paired=None):
        return audit.verify_paired_checkout(source or self.src, paired or self.paired)

    def assert_pass(self, result):
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["receipt"]["status"], "PASS")
        self.assertEqual(result["unexpected_paired_files"], [])

    def test_real_linked_sibling_worktrees_preserve_exact_denominator_and_cli(self):
        baseline = self.verify()
        self.assert_pass(baseline)
        source = self.link(self.src, "source-linked")
        paired = self.link(self.paired, "paired-linked")
        self.assertEqual(source.parent, paired.parent)
        self.assertTrue(audit._is_checkout_worktree_gitfile(source))
        self.assertTrue(audit._is_checkout_worktree_gitfile(paired))
        result = self.verify(source, paired)
        self.assert_pass(result)
        self.assertEqual(result["verified_identical_files"], baseline["verified_identical_files"])
        self.assertEqual(result["verified_overlay_files"], baseline["verified_overlay_files"])
        self.assertEqual(audit.compute_pairing_delta(source, paired), audit.compute_pairing_delta(self.src, self.paired))
        cli = subprocess.run(
            [sys.executable, str(_fixture.AUDIT_TOOL), "paired-verify",
             "--source-root", str(source), "--paired-root", str(paired)],
            env=self.env, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(cli.returncode, 0, cli.stderr)
        self.assert_pass(json.loads(cli.stdout))

    def test_relative_gitfile_is_valid(self):
        paired = self.link(self.paired, "relative-linked")
        gitdir = Path((paired / ".git").read_text().removeprefix("gitdir: ").strip())
        (paired / ".git").write_text(f"gitdir: {os.path.relpath(gitdir, paired)}\n")
        self.assert_pass(self.verify(paired=paired))

    def test_actual_checkout_metadata(self):
        marker = _fixture.REPO_ROOT / ".git"
        if marker.is_file():
            self.assertTrue(audit._is_checkout_worktree_gitfile(_fixture.REPO_ROOT))
        else:
            self.assertTrue(marker.is_dir())
            self.assertFalse(audit._is_checkout_worktree_gitfile(_fixture.REPO_ROOT))

    def test_fake_gitfiles_are_unexpected(self):
        for content in ("gitdir: /nonexistent/v18-gitdir\n", "not a gitfile\n", "gitdir: \n"):
            with self.subTest(content=content):
                (self.paired / ".git").write_text(content)
                result = self.verify()
                self.assertFalse(result["ok"])
                self.assertIn(".git", result["unexpected_paired_files"])

    def test_copied_authentic_gitfile_is_rejected_in_arbitrary_tree(self):
        linked = self.link(self.paired, "real-linked")
        arbitrary = self.base / "arbitrary"
        arbitrary.mkdir()
        (arbitrary / ".git").write_bytes((linked / ".git").read_bytes())
        self.assertFalse(audit._is_checkout_worktree_gitfile(arbitrary))
        files, _, _ = audit._walk_tree_entries(arbitrary)
        self.assertIn(".git", files)

    def test_non_worktree_repository_pointer_is_rejected(self):
        self.git(self.src, "init", "--template=")
        (self.paired / ".git").write_text(f"gitdir: {self.src / '.git'}\n")
        self.assertIn(".git", self.verify()["unexpected_paired_files"])

    def test_nested_gitfiles_are_not_exempt(self):
        linked = self.link(self.paired, "nested-linked")
        for rel in ("backend/.git", "frontend/.git", "backend/core/.git"):
            with self.subTest(rel=rel):
                marker = linked / rel
                marker.write_bytes((linked / ".git").read_bytes())
                result = self.verify(paired=linked)
                self.assertFalse(result["ok"])
                self.assertIn(rel, result["unexpected_paired_files"])
                marker.unlink()

    def test_unsafe_marker_symlinks_are_rejected(self):
        linked = self.link(self.paired, "symlink-linked")
        marker = linked / ".git"
        saved = self.base / "saved-marker"
        marker.rename(saved)
        for target in (saved, self.paired / ".git", self.base / "missing"):
            with self.subTest(target=target.name):
                marker.symlink_to(target)
                result = self.verify(paired=linked)
                self.assertFalse(result["ok"])
                self.assertIn("paired:.git", result["symlink_violations"])
                marker.unlink()

    def test_nonreciprocal_or_symlink_admin_metadata_is_rejected(self):
        linked = self.link(self.paired, "admin-linked")
        gitdir = Path((linked / ".git").read_text().removeprefix("gitdir: ").strip())
        backlink = gitdir / "gitdir"
        original = backlink.read_bytes()
        backlink.write_text(str(self.base / "other" / ".git") + "\n")
        self.assertIn(".git", self.verify(paired=linked)["unexpected_paired_files"])
        backlink.write_bytes(original)
        saved = self.base / "backlink"
        backlink.rename(saved)
        backlink.symlink_to(saved)
        self.assertIn(".git", self.verify(paired=linked)["unexpected_paired_files"])

    def test_inherited_git_routing_does_not_authenticate_fake_marker(self):
        linked = self.link(self.paired, "env-linked")
        with patch.dict(os.environ, {"GIT_DIR": str(self.src), "GIT_WORK_TREE": str(self.src)}):
            self.assertTrue(audit._is_checkout_worktree_gitfile(linked))
            self.assertFalse(audit._is_checkout_worktree_gitfile(self.src))

    def test_git_probe_errors_fail_closed(self):
        linked = self.link(self.paired, "probe-linked")
        for error in (FileNotFoundError("git"), subprocess.TimeoutExpired("git", 10)):
            with self.subTest(error=type(error).__name__):
                with patch.object(audit.subprocess, "run", side_effect=error):
                    self.assertFalse(audit._is_checkout_worktree_gitfile(linked))
                    files, _, _ = audit._walk_tree_entries(linked)
                    self.assertIn(".git", files)

    def test_symlink_gitdir_is_not_exempt(self):
        linked = self.link(self.paired, "alias-linked")
        marker = linked / ".git"
        gitdir = Path(marker.read_text().removeprefix("gitdir: ").strip())
        alias = self.base / "admin-alias"
        alias.symlink_to(gitdir, target_is_directory=True)
        marker.write_text(f"gitdir: {alias}\n")
        self.assertIn(".git", self.verify(paired=linked)["unexpected_paired_files"])

    def test_real_metadata_does_not_hide_private_unexpected_or_symlink_content(self):
        linked = self.link(self.paired, "strict-linked")
        for rel in ("backend/incoming/leaked.txt", "backend/core/rogue.py"):
            target = linked / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("unexpected\n")
        unsafe = linked / "backend/core/unsafe"
        unsafe.symlink_to(self.src, target_is_directory=True)
        result = self.verify(paired=linked)
        self.assertFalse(result["ok"])
        self.assertIn("backend/incoming/leaked.txt", result["leaked_private_paths"])
        self.assertIn("backend/core/rogue.py", result["unexpected_paired_files"])
        self.assertIn("paired:backend/core/unsafe", result["symlink_violations"])


if __name__ == "__main__":
    unittest.main()
