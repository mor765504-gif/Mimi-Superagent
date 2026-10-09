"""Offline verification and fault-injection test suite for agy-remote-control-verify.sh."""
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
REPAIRED_SCRIPT = ROOT / "deploy/gha/agy-remote-control-verify.sh"

# Original flawed script content preserved for negative baseline reproducibility proof
ORIGINAL_SCRIPT_LOGIC = r'''# Read-only verification of the AGY Remote Workbench environment.
set -u
sec() { printf '\n===== %s =====\n' "$*"; }
U="${TARGET_USER:-assisthub-agy}"
H="${TARGET_HOME:-/var/lib/assisthub-agy}"
P_INF=http://127.0.0.1:18082
P_REM=http://127.0.0.1:18083
W="${WORKSPACE_DIR:-$H/workspaces/assisthub}"
UID_AGY=$(id -u "$U")

as_agy() {
  runuser -u "$U" -- env -i USER="$U" LOGNAME="$U" HOME="$H" PATH="$H/.local/bin:/usr/local/bin:/usr/bin:/bin" \
    XDG_RUNTIME_DIR=/run/user/"$UID_AGY" DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/"$UID_AGY"/bus \
    AGY_CLI_DISABLE_AUTO_UPDATE=true HTTPS_PROXY="$P_REM" https_proxy="$P_REM" \
    HTTP_PROXY="$P_REM" http_proxy="$P_REM" ALL_PROXY="$P_REM" all_proxy="$P_REM" \
    NO_PROXY=localhost,127.0.0.1,::1 no_proxy=localhost,127.0.0.1,::1 "$@"
}

sec "1. Network Egress"
echo "direct:            $(curl -s --max-time 15 https://ipinfo.io/country || echo 'timed out')"
echo "via 18082 (infer): $(curl -s --max-time 15 -x "$P_INF" https://ipinfo.io/country || echo 'failed')"
echo "via 18083 (remote):$(curl -s --max-time 15 -x "$P_REM" https://ipinfo.io/country || echo 'failed')"
ss -ltnp 'sport = :18082' || true
ss -ltnp 'sport = :18083' || true

sec "2. Inference Gateway Health (18082 non-interference check)"
if [ -S /run/assisthub-agy/agy.sock ]; then
  echo "/run/assisthub-agy/agy.sock: present"
  ls -l /run/assisthub-agy/agy.sock
  as_agy systemctl --user is-active assisthub-agy || echo "warning: assisthub-agy service not active"
else
  echo "note: /run/assisthub-agy/agy.sock not present"
fi

sec "3. Remote Control Daemon State"
as_agy agy remote-control status || true

UNIT="antigravity-cli-daemon.service"
if ! as_agy systemctl --user cat "$UNIT" >/dev/null 2>&1; then
  UNIT=""
fi
if [ -n "$UNIT" ]; then
  echo "Remote Control Unit: $UNIT"
  as_agy systemctl --user is-active "$UNIT" || echo "Unit $UNIT not active"
  sec "4. Daemon Environment (18083 Proxy check)"
  as_agy systemctl --user show "$UNIT" -p Environment || true
  sec "4.1 Recent Daemon Logs"
  as_agy journalctl --user -u "$UNIT" -n 30 --no-pager || true
else
  echo "No dedicated systemd user unit found; checking background processes:"
  pgrep -u "$U" -a -f "remote-control" || true
fi

sec "5. Security & Isolation"
if pgrep -u 0 -f "remote-control" >/dev/null 2>&1; then
  echo "FAIL: remote-control process found running as root!"
else
  echo "OK: No remote-control process running as root"
fi

echo "Checking for unexpected public listeners from assisthub-agy processes:"
PUBLIC_LISTEN=$(ss -tulpn | grep "uid:$UID_AGY" | grep -E '0\.0\.0\.0|:::' || true)
if [ -n "$PUBLIC_LISTEN" ]; then
  echo "WARNING: assisthub-agy is listening on public interfaces:"
  echo "$PUBLIC_LISTEN"
else
  echo "OK: No public (0.0.0.0 / ::) listeners owned by $U"
fi

echo -n "Check $U cannot read Core DB: "
if runuser -u "$U" -- ls /var/lib/assisthub-core >/dev/null 2>&1; then
  echo "FAIL: $U can access /var/lib/assisthub-core"
else
  echo "OK (access denied)"
fi

echo -n "Check $U cannot write to production release: "
if [ -d /opt/assisthub-lean/current ]; then
  if runuser -u "$U" -- test -w /opt/assisthub-lean/current; then
    echo "FAIL: $U can write to /opt/assisthub-lean/current"
  else
    echo "OK (read-only)"
  fi
else
  echo "OK (/opt/assisthub-lean/current not present on this host)"
fi

echo "Workspace check:"
ls -ld "$W" 2>/dev/null || echo "Workspace $W not found"

sec "Verification Complete"
exit 0
'''

DISPATCHER_PY = r'''import os, sys
name = os.path.basename(sys.argv[0])
args = sys.argv[1:]
fault = os.environ.get('FAULT_SCENARIO', '')
workspace = os.environ.get('TEST_WORKSPACE', '')

if name == 'id':
    if args == ['-u', 'assisthub-agy'] or args == ['assisthub-agy']:
        print('987')
    elif args == ['-u']:
        print('0')
    else:
        print('0')

elif name == 'curl':
    if '-x' in args:
        idx = args.index('-x')
        proxy = args[idx + 1]
        if '18082' in proxy:
            print('KR')
        elif '18083' in proxy:
            if fault == 'proxy_down':
                print('curl: (7) Failed to connect to 127.0.0.1 port 18083', file=sys.stderr)
                sys.exit(7)
            elif fault == 'proxy_wrong':
                print('US')
            else:
                print('KR')
    else:
        print('HK')

elif name == 'ss':
    if fault == 'ss_fail':
        print('ss: fatal: netlink error communicating with kernel socket layer', file=sys.stderr)
        sys.exit(1)
    full_cmd = ' '.join(args)
    if 'sport = :18082' in full_cmd:
        print('LISTEN 0 4096 127.0.0.1:18082 0.0.0.0:* users:(("sing-box",pid=1261255,fd=13))')
    elif 'sport = :18083' in full_cmd:
        print('LISTEN 0 4096 127.0.0.1:18083 0.0.0.0:* users:(("sing-box",pid=1261255,fd=14))')
    elif '-tulpne' in args:
        lines = [
            'Netid State Recv-Q Send-Q Local Address:Port Peer Address:Port Process',
            'tcp LISTEN 0 4096 127.0.0.1:18082 0.0.0.0:* users:(("sing-box",pid=1261255,fd=13)) ino:48580408',
            'tcp LISTEN 0 4096 127.0.0.1:18083 0.0.0.0:* users:(("sing-box",pid=1261255,fd=14)) ino:48580409',
            'tcp LISTEN 0 4096 127.0.0.1:41477 0.0.0.0:* users:(("agy",pid=1263127,fd=14)) uid:987 ino:48589422',
        ]
        if fault == 'public_port':
            lines.append('tcp LISTEN 0 4096 0.0.0.0:8080 0.0.0.0:* users:(("agy",pid=1263127,fd=15)) uid:987 ino:48589999')
        print('\n'.join(lines))
    elif '-tulpn' in args:
        lines = [
            'Netid State Recv-Q Send-Q Local Address:Port Peer Address:Port Process',
            'tcp LISTEN 0 4096 127.0.0.1:18082 0.0.0.0:* users:(("sing-box",pid=1261255,fd=13))',
            'tcp LISTEN 0 4096 127.0.0.1:18083 0.0.0.0:* users:(("sing-box",pid=1261255,fd=14))',
            'tcp LISTEN 0 4096 127.0.0.1:41477 0.0.0.0:* users:(("agy",pid=1263127,fd=14))',
        ]
        if fault == 'public_port':
            lines.append('tcp LISTEN 0 4096 0.0.0.0:8080 0.0.0.0:* users:(("agy",pid=1263127,fd=15))')
        elif fault == 'proxy_wildcard_v6':
            lines.append('tcp LISTEN 0 4096 [::]:18082 [::]:* users:(("sing-box",pid=1261255,fd=13))')
        print('\n'.join(lines))

elif name == 'systemctl':
    if 'is-active' in args:
        if fault == 'service_down' and 'antigravity-cli-daemon' in ' '.join(args):
            print('inactive')
            sys.exit(3)
        print('active')
    elif 'show' in args:
        if '-p' in args and 'MainPID' in args:
            print('0' if fault == 'service_down' else '1263127')
        elif '-p' in args and 'Environment' in args:
            print('HTTPS_PROXY=http://127.0.0.1:18083 https_proxy=http://127.0.0.1:18083')
        elif 'ProtectSystem' in ' '.join(args):
            print('ProtectSystem=no\nProtectHome=no')
    elif 'cat' in args:
        print('[Service]\nExecStart=/var/lib/assisthub-agy/.local/bin/agy remote-control serve')

elif name == 'pgrep':
    if '-u' in args and '0' in args:
        sys.exit(1)
    elif '-u' in args and 'assisthub-agy' in args:
        if fault == 'service_down':
            sys.exit(1)
        print('1263127')

elif name == 'runuser':
    dash_idx = args.index('--') if '--' in args else -1
    subcmd = args[dash_idx + 1:] if dash_idx != -1 else args
    cmd_str = ' '.join(subcmd)
    if 'git' in subcmd:
        if 'rev-parse' in subcmd and '--is-inside-work-tree' in subcmd:
            if fault == 'git_missing':
                print('fatal: not a git repository', file=sys.stderr)
                sys.exit(128)
            print('true')
        elif 'remote' in subcmd and 'get-url' in subcmd:
            if fault == 'untrusted_remote':
                print('https://evil.com/mor765504-gif/assisthub.git')
            else:
                print('https://github.com/mor765504-gif/assisthub.git')
        elif 'branch' in subcmd and '--show-current' in subcmd:
            print('dev/remote-workbench')
        elif 'rev-parse' in subcmd and '--short=12' in subcmd:
            print('f9c7db03222b')
        elif 'rev-parse' in subcmd and '@{u}' in subcmd:
            if fault == 'missing_upstream':
                print('none')
            else:
                print('origin/dev/remote-workbench')
        elif 'status' in subcmd and '--porcelain' in subcmd:
            print('')
    elif 'assisthub-core' in cmd_str or 'core.db' in cmd_str:
        if fault == 'core_access':
            print('core.db  blobs  backups')
            sys.exit(0)
        print('ls: cannot open directory: Permission denied', file=sys.stderr)
        sys.exit(1)
    elif 'test -w' in cmd_str or 'assisthub-lean' in cmd_str:
        if fault == 'lean_write':
            sys.exit(0)
        sys.exit(1)
    elif 'journalctl' in subcmd:
        if fault == 'journal_unreadable':
            print('No journal files were opened due to insufficient permissions.', file=sys.stderr)
            sys.exit(1)
        print('Oct 08 01:17:15 hk-vps-01 agy[1261897]: Authenticated as mor765504@gmail.com')
        print('Oct 08 01:19:41 hk-vps-01 agy[1263127]: Authenticated as mor765504@gmail.com')
    elif 'systemctl' in subcmd:
        os.execvp('systemctl', ['systemctl'] + subcmd[subcmd.index('systemctl') + 1:])
    elif 'env' in subcmd:
        inner = subcmd[subcmd.index('env') + 1:]
        while inner and (inner[0].startswith('-') or '=' in inner[0]):
            inner.pop(0)
        if inner:
            os.execvp(inner[0], inner)

elif name == 'journalctl':
    if fault == 'journal_unreadable':
        print('Hint: You are currently not seeing messages from the system.', file=sys.stderr)
        print('No journal files were opened due to insufficient permissions.', file=sys.stderr)
        sys.exit(1)
    print('Oct 08 01:17:15 hk-vps-01 agy[1261897]: Started antigravity-cli-daemon.service')
    print('Oct 08 01:17:15 hk-vps-01 agy[1261897]: Authenticated as mor765504@gmail.com')
    print('Oct 08 01:19:41 hk-vps-01 agy[1263127]: Started antigravity-cli-daemon.service')
    print('Oct 08 01:19:41 hk-vps-01 agy[1263127]: Authenticated as mor765504@gmail.com')

elif name == 'readlink':
    if fault == 'cwd_mismatch':
        print('/var/lib/assisthub-agy')
    else:
        print(workspace or '/var/lib/assisthub-agy/workspaces/assisthub')

elif name == 'stat':
    if 'proc' in ' '.join(args):
        print('987')
    elif 'keyrings' in ' '.join(args):
        if '-c' in args:
            print('700 assisthub-agy:assisthub-agy')
        else:
            print('700')
    elif '-u' in args or '%u' in ' '.join(args):
        print('987')
    else:
        print('assisthub-agy:assisthub-agy')

else:
    sys.exit(0)
'''


class AgyRemoteControlVerifyTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="agy-verify-test-")
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)
        self.bin_dir = self.root / "bin"
        self.bin_dir.mkdir()

        # Workspace directory
        self.workspace = self.root / "workspaces/assisthub"
        self.workspace.mkdir(parents=True)

        # Mock drop-in directory
        self.dropin_dir = self.root / ".config/systemd/user/antigravity-cli-daemon.service.d"
        self.dropin_dir.mkdir(parents=True)
        (self.dropin_dir / "10-proxy.conf").write_text("[Service]\nEnvironment=HTTPS_PROXY=http://127.0.0.1:18083\n")

        # Mock socket directory
        self.sock_dir = self.root / "run/assisthub-agy"
        self.sock_dir.mkdir(parents=True)
        self.sock_path = self.sock_dir / "agy.sock"
        self.server_sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server_sock.bind(str(self.sock_path))
        self.addCleanup(self.server_sock.close)

        # Fake proc entries
        self.proc_dir = self.root / "proc/1263127"
        self.proc_dir.mkdir(parents=True)
        (self.proc_dir / "cmdline").write_bytes(b"/var/lib/assisthub-agy/.local/bin/agy\0remote-control\0serve\0")
        (self.proc_dir / "cwd").symlink_to(self.workspace)

        # Fake Core & Lean directories for standard boundaries
        self.core_dir = self.root / "var/lib/assisthub-core"
        self.core_dir.mkdir(parents=True)
        self.lean_dir = self.root / "opt/assisthub-lean/current"
        self.lean_dir.mkdir(parents=True)

        # Install mock binaries
        for tool in ("id", "curl", "ss", "systemctl", "pgrep", "runuser", "journalctl", "readlink", "stat"):
            tool_path = self.bin_dir / tool
            tool_path.write_text(f"#!{sys.executable}\n" + DISPATCHER_PY)
            tool_path.chmod(0o755)

        self.env = os.environ.copy()
        self.env.update(
            PATH=str(self.bin_dir) + os.pathsep + self.env.get("PATH", ""),
            TARGET_HOME=str(self.root),
            WORKSPACE_DIR=str(self.workspace),
            TEST_WORKSPACE=str(self.workspace),
            PROC_BASE=str(self.root / "proc"),
            CORE_DIR=str(self.core_dir),
            LEAN_DIR=str(self.lean_dir),
        )

        # Create temporary copies of original and repaired scripts with patched socket path
        self.orig_script = self.root / "agy-remote-control-verify.orig.sh"
        orig_content = ORIGINAL_SCRIPT_LOGIC.replace("/run/assisthub-agy/agy.sock", str(self.sock_path))
        self.orig_script.write_text(orig_content)
        self.orig_script.chmod(0o755)

        self.new_script = self.root / "agy-remote-control-verify.repaired.sh"
        new_content = REPAIRED_SCRIPT.read_text().replace("/run/assisthub-agy/agy.sock", str(self.sock_path))
        self.new_script.write_text(new_content)
        self.new_script.chmod(0o755)

    def run_script(self, script_path, fault="", extra_env=None):
        env = self.env.copy()
        if fault:
            env["FAULT_SCENARIO"] = fault
        if extra_env:
            env.update(extra_env)
        res = subprocess.run(["bash", str(script_path)], env=env, capture_output=True, text=True)
        return res

    # =========================================================================
    # Phase 2: Counter-example reproduction on OLD script
    # Demonstrating that the old script falsely reported 0 (success) on faults!
    # =========================================================================

    def test_original_script_falsely_reports_success_on_service_down(self):
        res = self.run_script(self.orig_script, fault="service_down")
        self.assertEqual(res.returncode, 0, f"Original script masked service_down failure with exit code {res.returncode}")
        self.assertIn("Verification Complete", res.stdout)

    def test_original_script_falsely_reports_success_on_proxy_failure(self):
        res = self.run_script(self.orig_script, fault="proxy_down")
        self.assertEqual(res.returncode, 0, f"Original script masked proxy_down failure with exit code {res.returncode}")
        self.assertIn("via 18083 (remote):failed", res.stdout)
        self.assertIn("Verification Complete", res.stdout)

    def test_original_script_falsely_reports_success_on_core_db_access_leak(self):
        res = self.run_script(self.orig_script, fault="core_access")
        self.assertEqual(res.returncode, 0, f"Original script masked core_access failure with exit code {res.returncode}")
        self.assertIn("FAIL: assisthub-agy can access /var/lib/assisthub-core", res.stdout)
        self.assertIn("Verification Complete", res.stdout)

    def test_original_script_falsely_reports_success_on_production_release_writable(self):
        fake_opt = self.root / "opt/assisthub-lean/current"
        fake_opt.mkdir(parents=True, exist_ok=True)
        orig_text = self.orig_script.read_text().replace("/opt/assisthub-lean/current", str(fake_opt))
        self.orig_script.write_text(orig_text)

        res = self.run_script(self.orig_script, fault="lean_write")
        self.assertEqual(res.returncode, 0, f"Original script masked lean_write failure with exit code {res.returncode}")
        self.assertIn("FAIL: assisthub-agy can write", res.stdout)
        self.assertIn("Verification Complete", res.stdout)

    def test_original_script_falsely_reports_success_on_public_port_leak(self):
        res = self.run_script(self.orig_script, fault="public_port")
        self.assertEqual(res.returncode, 0)
        self.assertIn("OK: No public (0.0.0.0 / ::) listeners owned by assisthub-agy", res.stdout)

    def test_original_script_falsely_reports_success_on_unreadable_journal(self):
        res = self.run_script(self.orig_script, fault="journal_unreadable")
        self.assertEqual(res.returncode, 0)
        self.assertIn("No journal files were opened due to insufficient permissions", res.stderr + res.stdout)
        self.assertIn("Verification Complete", res.stdout)

    def test_original_script_falsely_reports_success_on_ss_failure(self):
        res = self.run_script(self.orig_script, fault="ss_fail")
        # Defect demonstration: Old script swallows ss error via || true and claims "OK: No public listeners"
        self.assertEqual(res.returncode, 0)
        self.assertIn("OK: No public (0.0.0.0 / ::) listeners owned by assisthub-agy", res.stdout)

    def test_original_script_falsely_reports_success_on_missing_core_dir(self):
        # Defect demonstration: Old script treats missing core dir as "OK (access denied)"
        res = self.run_script(self.orig_script, fault="")
        self.assertEqual(res.returncode, 0)
        self.assertIn("Check assisthub-agy cannot read Core DB: OK (access denied)", res.stdout)

    # =========================================================================
    # Phase 2: Verification of REPAIRED script
    # Proving that repaired script reliably catches all faults and reports FAIL/UNKNOWN
    # =========================================================================

    def test_repaired_script_detects_service_down(self):
        res = self.run_script(self.new_script, fault="service_down")
        self.assertNotEqual(res.returncode, 0, "Repaired script must exit non-zero when daemon is not running")
        self.assertIn("[FAIL] 3.1_DAEMON_UNIT", res.stdout)
        self.assertIn("OVERALL STATUS: FAIL", res.stdout)

    def test_repaired_script_detects_proxy_down_or_wrong(self):
        for fault in ("proxy_down", "proxy_wrong"):
            with self.subTest(fault=fault):
                res = self.run_script(self.new_script, fault=fault)
                self.assertNotEqual(res.returncode, 0, f"Repaired script must exit non-zero for {fault}")
                self.assertIn("[FAIL] 1.3_EGRESS_18083", res.stdout)
                self.assertIn("OVERALL STATUS: FAIL", res.stdout)

    def test_repaired_script_detects_proxy_wildcard_v6_as_fail(self):
        res = self.run_script(self.new_script, fault="proxy_wildcard_v6")
        self.assertEqual(res.returncode, 1, "Repaired script must exit 1 on public/wildcard proxy binding")
        self.assertIn("[FAIL] 1.4_PROXY_BINDING", res.stdout)
        self.assertIn("OVERALL STATUS: FAIL", res.stdout)

    def test_repaired_script_detects_core_db_access_leak(self):
        res = self.run_script(self.new_script, fault="core_access")
        self.assertNotEqual(res.returncode, 0, "Repaired script must exit non-zero if Core DB is accessible")
        self.assertIn("[FAIL] 5.1_CORE_READ_DENIAL", res.stdout)
        self.assertIn("OVERALL STATUS: FAIL", res.stdout)

    def test_repaired_script_detects_missing_core_dir_as_unknown(self):
        nonexistent = str(self.root / "nonexistent-core")
        res = self.run_script(self.new_script, fault="", extra_env={"CORE_DIR": nonexistent})
        self.assertEqual(res.returncode, 2, "Repaired script must exit 2 (UNKNOWN) when required Core DB dir is absent")
        self.assertIn("[UNKNOWN] 5.1_CORE_READ_DENIAL", res.stdout)
        self.assertIn("OVERALL STATUS: UNKNOWN", res.stdout)

    def test_repaired_script_detects_production_release_writable(self):
        res = self.run_script(self.new_script, fault="lean_write")
        self.assertNotEqual(res.returncode, 0, "Repaired script must exit non-zero if production release is writable")
        self.assertIn("[FAIL] 5.2_LEAN_WRITE_DENIAL", res.stdout)
        self.assertIn("OVERALL STATUS: FAIL", res.stdout)

    def test_repaired_script_detects_missing_lean_dir_as_unknown(self):
        nonexistent = str(self.root / "nonexistent-lean")
        res = self.run_script(self.new_script, fault="", extra_env={"LEAN_DIR": nonexistent})
        self.assertEqual(res.returncode, 2, "Repaired script must exit 2 (UNKNOWN) when required Lean release dir is absent")
        self.assertIn("[UNKNOWN] 5.2_LEAN_WRITE_DENIAL", res.stdout)
        self.assertIn("OVERALL STATUS: UNKNOWN", res.stdout)

    def test_repaired_script_detects_public_port_leak(self):
        res = self.run_script(self.new_script, fault="public_port")
        self.assertNotEqual(res.returncode, 0, "Repaired script must exit non-zero if public listening port is open")
        self.assertIn("[FAIL] 4.1_NO_PUBLIC_LISTENERS", res.stdout)
        self.assertIn("OVERALL STATUS: FAIL", res.stdout)

    def test_repaired_script_detects_ss_failure_as_unknown(self):
        res = self.run_script(self.new_script, fault="ss_fail")
        self.assertEqual(res.returncode, 2, "Repaired script must exit 2 (UNKNOWN) when ss command fails")
        self.assertIn("[UNKNOWN] 1.4_PROXY_BINDING", res.stdout)
        self.assertIn("OVERALL STATUS: UNKNOWN", res.stdout)

    def test_repaired_script_detects_unreadable_journal_as_unknown(self):
        res = self.run_script(self.new_script, fault="journal_unreadable")
        self.assertNotEqual(res.returncode, 0, "Repaired script must exit non-zero if audit logs are unreadable")
        self.assertIn("[UNKNOWN] 7.1_AUDIT_LOG_ACCESS", res.stdout)
        self.assertIn("OVERALL STATUS: UNKNOWN", res.stdout)

    def test_repaired_script_detects_git_workspace_missing(self):
        res = self.run_script(self.new_script, fault="git_missing")
        self.assertNotEqual(res.returncode, 0, "Repaired script must exit non-zero if git repository is missing")
        self.assertIn("[FAIL] 6.3_GIT_REPO", res.stdout)
        self.assertIn("OVERALL STATUS: FAIL", res.stdout)

    def test_repaired_script_detects_untrusted_remote_as_fail(self):
        res = self.run_script(self.new_script, fault="untrusted_remote")
        self.assertEqual(res.returncode, 1, "Repaired script must exit 1 (FAIL) when remote origin is untrusted")
        self.assertIn("[FAIL] 6.4_GIT_REMOTE", res.stdout)
        self.assertIn("OVERALL STATUS: FAIL", res.stdout)

    def test_repaired_script_detects_missing_upstream_as_fail(self):
        res = self.run_script(self.new_script, fault="missing_upstream")
        self.assertEqual(res.returncode, 1, "Repaired script must exit 1 (FAIL) when upstream branch tracking is missing")
        self.assertIn("[FAIL] 6.5_GIT_BRANCH", res.stdout)
        self.assertIn("OVERALL STATUS: FAIL", res.stdout)

    def test_repaired_script_passes_when_all_conditions_normal(self):
        res = self.run_script(self.new_script, fault="")
        self.assertEqual(res.returncode, 0, f"Repaired script must exit 0 on normal conditions:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
        self.assertIn("OVERALL STATUS: PASS (all mandatory checks passed)", res.stdout)
        self.assertIn("FAIL:    0", res.stdout)
        self.assertIn("UNKNOWN: 0", res.stdout)
        self.assertIn("[INFO] 5.4_ISOLATION_LEVEL", res.stdout)
        self.assertIn("UID_ISOLATION_ONLY", res.stdout)
        # Ensure 5.4 is NOT counted as a PASS
        self.assertNotIn("[PASS] 5.4_ISOLATION_LEVEL", res.stdout)


if __name__ == "__main__":
    unittest.main()
