"""Offline ACL watcher checks; all account/ACL commands use synthetic fakes."""
import configparser
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest


SYSTEMD = Path(__file__).resolve().parents[1]
SCRIPT = SYSTEMD / "hermes-config-acl.sh"
TARGET = "/home/hermes/.hermes/config.yaml"
BASE_ACL = "user::rw-\ngroup::r--\nother::---\n"


class UnitTests(unittest.TestCase):
    def unit(self, name):
        parser = configparser.ConfigParser(interpolation=None, strict=True)
        parser.optionxform = str
        self.assertEqual(parser.read(SYSTEMD / name), [str(SYSTEMD / name)])
        return parser

    def test_path_has_only_change_trigger_and_no_level_trigger(self):
        unit = self.unit("hermes-config-acl.path")
        self.assertEqual(unit["Path"]["PathChanged"], TARGET)
        for trigger in ("PathExists", "PathExistsGlob", "DirectoryNotEmpty"):
            self.assertNotIn(trigger, unit["Path"])
        self.assertEqual(set(unit["Path"]), {"PathChanged", "Unit"})
        self.assertEqual(unit["Path"]["Unit"], "hermes-config-acl.service")
        self.assertEqual(unit["Install"]["WantedBy"], "paths.target")

    def test_service_runs_root_without_test_path_or_home_obstruction(self):
        service = self.unit("hermes-config-acl.service")["Service"]
        self.assertEqual(service["Type"], "oneshot")
        self.assertEqual(service["User"], "root")
        self.assertEqual(service["ProtectSystem"], "strict")
        self.assertEqual(service["ReadWritePaths"], "/home/hermes/.hermes")
        self.assertEqual(service["NoNewPrivileges"], "yes")
        self.assertEqual(service["PrivateTmp"], "yes")
        self.assertEqual(service["ProtectHome"], "no")
        self.assertEqual(shlex.split(service["ExecStart"]), [
            "/bin/bash", "/usr/local/libexec/assisthub/hermes-config-acl.sh"])

    def test_script_syntax_and_strict_mode(self):
        self.assertTrue(SCRIPT.is_file())
        self.assertIn("set -euo pipefail", SCRIPT.read_text())
        self.assertIn("target=${1-" + TARGET + "}", SCRIPT.read_text())
        result = subprocess.run(["bash", "-n", str(SCRIPT)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


class ScriptTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(SCRIPT.is_file(), "Implementation script is required")
        temporary = tempfile.TemporaryDirectory(prefix="synthetic-hermes-acl-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        # A leading dash and spaces also exercise option termination and quoting.
        self.target = self.root / "-synthetic config.yaml"
        self.target.write_text("synthetic-config-content\n")
        self.target.chmod(0o640)
        self.acl = self.root / "acl"
        self.acl.write_text(BASE_ACL)
        self.calls = self.root / "calls.jsonl"
        self.env = os.environ.copy()
        self.env.update(PATH=str(self.bin) + os.pathsep + self.env["PATH"],
                        FIXTURE_TARGET=str(self.target), FIXTURE_ACL=str(self.acl),
                        FIXTURE_CALLS=str(self.calls), FIXTURE_OWNER="hermes",
                        FIXTURE_ACL_ERROR="0", FIXTURE_SET_ERROR="0")
        self.fake("stat", """assert sys.argv[1:] == ['-c', '%U', '--', os.environ['FIXTURE_TARGET']]
print(os.environ['FIXTURE_OWNER'])
""")
        self.fake("getfacl", """assert sys.argv[1:] == ['-cp', '--', os.environ['FIXTURE_TARGET']]
if os.environ['FIXTURE_ACL_ERROR'] == '1':
    sys.exit(1)
sys.stdout.write(Path(os.environ['FIXTURE_ACL']).read_text())
""")
        self.fake("setfacl", """with Path(os.environ['FIXTURE_CALLS']).open('a') as stream:
    stream.write(json.dumps(sys.argv[1:]) + '\\n')
if os.environ['FIXTURE_SET_ERROR'] == '1':
    sys.exit(1)
args = sys.argv[1:]
no_recalculate = args[0] == '-n'
if no_recalculate:
    args = args[1:]
assert args[0] == '-m' and args[2:] == ['--', os.environ['FIXTURE_TARGET']]
path = Path(os.environ['FIXTURE_ACL'])
entries = {}
for line in path.read_text().splitlines():
    kind, name, permissions = line.split(':', 2)
    entries[kind, name] = permissions.split()[0]
for entry in args[1].split(','):
    kind, name, permissions = entry.split(':')
    kind = {'u': 'user', 'm': 'mask'}.get(kind, kind)
    entries[kind, name] = 'r--' if permissions == 'r' else permissions
if not no_recalculate:
    bits = 0
    for (kind, name), permissions in entries.items():
        if kind == 'group' or (kind == 'user' and name):
            bits |= sum(bit for char, bit in zip(permissions, (4, 2, 1)) if char != '-')
    entries['mask', ''] = ''.join(char if bits & bit else '-'
                                for char, bit in zip('rwx', (4, 2, 1)))
path.write_text(''.join(f'{kind}:{name}:{permissions}\\n'
                        for (kind, name), permissions in entries.items()))
""")

    def fake(self, name, body):
        path = self.bin / name
        path.write_text(f"#!{sys.executable}\nimport json, os, sys\nfrom pathlib import Path\n" + body)
        path.chmod(0o755)

    def run_script(self, *args):
        return subprocess.run(["bash", str(SCRIPT), *map(str, args)], env=self.env,
                              capture_output=True, text=True)

    def call_list(self):
        if not self.calls.exists():
            return []
        return [json.loads(line) for line in self.calls.read_text().splitlines()]

    def snapshot(self):
        info = self.target.stat()
        return self.target.read_bytes(), info.st_uid, info.st_gid, info.st_mode

    def assert_refused(self, result, exit_code=65):
        self.assertEqual(result.returncode, exit_code, result.stderr)
        self.assertNotIn("synthetic-config-content", result.stdout + result.stderr)
        for line in self.acl.read_text().splitlines():
            self.assertNotIn(line, result.stdout + result.stderr)
        self.assertEqual(self.call_list(), [])

    def expected_call(self, mask="r--"):
        return ["-n", "-m", f"u:assisthub-core:r,m::{mask}", "--", str(self.target)]

    def acl_entries(self):
        return {tuple(line.split(':', 2)[:2]): line.split(':', 2)[2].split()[0]
                for line in self.acl.read_text().splitlines()}

    def test_mode_640_plain_file_exact_grant_once_and_repeat_noop(self):
        before = self.snapshot()
        for _ in range(2):
            result = self.run_script(self.target)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn("synthetic-config-content", result.stdout + result.stderr)
        self.assertEqual(self.call_list(), [self.expected_call()])
        entries = self.acl_entries()
        self.assertEqual(entries['user', 'assisthub-core'], 'r--')
        self.assertEqual(entries['group', ''], 'r--')
        self.assertEqual(entries['mask', ''], 'r--')
        self.assertEqual(self.snapshot(), before)

    def test_mode_600_without_extended_acl_succeeds(self):
        self.target.chmod(0o600)
        self.acl.write_text("user::rw-\ngroup::---\nother::---\n")
        before = self.snapshot()
        result = self.run_script(self.target)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.call_list(), [self.expected_call()])
        self.assertEqual(self.acl_entries(), {('user', ''): 'rw-',
                                             ('user', 'assisthub-core'): 'r--',
                                             ('group', ''): '---', ('mask', ''): 'r--',
                                             ('other', ''): '---'})
        self.assertEqual(self.snapshot(), before)

    def test_symlink_refused_and_target_unchanged(self):
        before = self.snapshot()
        link = self.root / "config-link.yaml"
        link.symlink_to(self.target)
        self.assert_refused(self.run_script(link))
        self.assertTrue(link.is_symlink())
        self.assertEqual(self.snapshot(), before)

    def test_dangling_symlink_refused(self):
        link = self.root / "dangling.yaml"
        link.symlink_to(self.root / "absent")
        self.assert_refused(self.run_script(link))

    def test_wrong_owner_refused(self):
        self.env["FIXTURE_OWNER"] = "synthetic-other-owner"
        before = self.snapshot()
        self.assert_refused(self.run_script(self.target))
        self.assertEqual(self.snapshot(), before)

    def test_existing_exact_acl_noop(self):
        self.acl.write_text("user::rw-\nuser:assisthub-core:r--\ngroup::r--\nmask::r--\nother::---\n")
        before = self.snapshot()
        before_acl = self.acl.read_text()
        result = self.run_script(self.target)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.call_list(), [])
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.acl.read_text(), before_acl)

    def test_existing_exact_raw_grant_masked_read_repaired_or_refused(self):
        for mask in ('---', '--x', '-w-', '-wx'):
            for unrelated in ('---', 'r--'):
                with self.subTest(mask=mask, unrelated=unrelated):
                    self.calls.unlink(missing_ok=True)
                    acl = ("user::rw-\nuser:assisthub-core:r--\t#effective:---\n"
                           f"group::{unrelated}\nmask::{mask}\nother::---\n")
                    self.acl.write_text(acl)
                    before = self.snapshot()
                    result = self.run_script(self.target)
                    if unrelated == 'r--':
                        self.assert_refused(result)
                        self.assertEqual(self.acl.read_text(), acl)
                    else:
                        self.assertEqual(result.returncode, 0, result.stderr)
                        entries = self.acl_entries()
                        self.assertEqual(entries['mask', ''], 'r' + mask[1:])
                        self.assertEqual(entries['user', 'assisthub-core'], 'r--')
                        self.assertEqual(entries['group', ''], unrelated)
                        self.assertEqual(self.call_list(), [self.expected_call('r' + mask[1:])])
                        self.assertEqual(self.run_script(self.target).returncode, 0)
                        self.assertEqual(len(self.call_list()), 1)
                    self.assertEqual(self.snapshot(), before)

    def test_acl_lookup_failure_closed(self):
        self.env["FIXTURE_ACL_ERROR"] = "1"
        self.assert_refused(self.run_script(self.target), exit_code=1)

    def test_missing_file_and_directory_refused(self):
        for path in (self.root / "absent.yaml", self.root):
            with self.subTest(path=path):
                self.assert_refused(self.run_script(path))

    def test_extra_arguments_refused(self):
        self.assert_refused(self.run_script(self.target, self.target), exit_code=64)

    def test_unmasking_existing_read_permissions_refused(self):
        for entry in ('group::r--', 'user:foo:r--', 'group:foo:r--'):
            acl = "user::rw-\n" + ("" if entry.startswith('group::') else "group::---\n")
            acl += entry + "\t#effective:---\nmask::---\nother::---\n"
            with self.subTest(acl=acl):
                self.acl.write_text(acl)
                before = self.snapshot()
                result = self.run_script(self.target)
                self.assert_refused(result)
                self.assertIn('effective permissions', result.stderr)
                self.assertEqual(self.acl.read_text(), acl)
                self.assertEqual(self.snapshot(), before)

    def test_masked_write_permissions_remain_masked(self):
        for entry in ('group::rw-', 'user:foo:rw-', 'group:foo:rw-'):
            with self.subTest(entry=entry):
                self.calls.unlink(missing_ok=True)
                acl = "user::rw-\n" + ("" if entry.startswith('group::') else "group::r--\n")
                self.acl.write_text(acl + entry + "\t#effective:r--\nmask::r--\nother::---\n")
                result = self.run_script(self.target)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.call_list(), [self.expected_call()])
                entries = self.acl_entries()
                self.assertEqual(entries['mask', ''], 'r--')
                self.assertEqual(entries[tuple(entry.split(':')[:2])], 'rw-')

    def test_existing_core_rw_grant_replaced_and_old_mask_bits_preserved(self):
        self.acl.write_text("user::rw-\nuser:assisthub-core:rw-\ngroup::-wx\nmask::-wx\nother::---\n")
        result = self.run_script(self.target)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.call_list(), [self.expected_call('rwx')])
        entries = self.acl_entries()
        self.assertEqual(entries['user', 'assisthub-core'], 'r--')
        self.assertEqual(entries['group', ''], '-wx')
        self.assertEqual(entries['mask', ''], 'rwx')

    def test_missing_group_and_invalid_permissions_refused(self):
        for acl in ("user::rw-\nother::---\n", "user::rw-\ngroup::bad\nother::---\n",
                    "user::rw-\ngroup::---\nuser:foo:bad\nother::---\n",
                    "user::rw-\ngroup::---\nmask::bad\nother::---\n"):
            with self.subTest(acl=acl):
                self.acl.write_text(acl)
                self.assert_refused(self.run_script(self.target))
                self.assertEqual(self.acl.read_text(), acl)

    def test_setfacl_failure_is_reported(self):
        self.env["FIXTURE_SET_ERROR"] = "1"
        result = self.run_script(self.target)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.call_list(), [self.expected_call()])


if __name__ == "__main__":
    unittest.main()
