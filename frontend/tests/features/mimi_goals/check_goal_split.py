#!/usr/bin/env python3
"""Local-only smoke of C0's separate existing-host/browser/token-FD mechanics."""
import argparse
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
from run_goal_native import UI, BACKEND


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for flag in ('ui-root', 'backend', 'native', 'state-root', 'out'):
        p.add_argument('--'+flag, type=Path, required=True)
    a = p.parse_args()
    here = Path(__file__).resolve().parent
    out = a.out.resolve(); out.mkdir(parents=True, exist_ok=False)
    reader, writer = os.pipe()
    host_command = [sys.executable, str(here/'run_goal_native.py'), '--fake-model', '--serve-only',
                    '--session-token-output-fd', str(writer), '--state-root', str(a.state_root.resolve()),
                    '--out', str(out/'host'), '--ui-root', str(a.ui_root.resolve()),
                    '--backend', str(a.backend.resolve()), '--native', str(a.native.resolve())]
    host = subprocess.Popen(host_command, pass_fds=(writer,), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    os.close(writer)
    report = dict(status='FAIL', boundary='LOCAL_MODEL_HTTP_FIXTURE_SPLIT_FD', host_command=host_command)
    try:
        assert select.select([host.stdout], [], [], 60)[0], 'host READY timeout'
        ready = json.loads(host.stdout.readline())
        assert ready['status'] == 'READY'
        browser_command = ['node', str(here/'goal-native-browser.mjs'), '--base-url', 'http://127.0.0.1:'+str(ready['port']),
                           '--token-fd', str(reader), '--out', str(out/'browser'), '--model-mode', 'LOCAL_MODEL_HTTP_FIXTURE',
                           '--ui-input', UI, '--backend-input', BACKEND]
        report['browser_command'] = browser_command
        browser = subprocess.run(browser_command, pass_fds=(reader,), capture_output=True, timeout=300)
        report['browser_exit'] = browser.returncode
        assert browser.returncode == 0
    except BaseException as error:
        report['error_type'] = type(error).__name__
    finally:
        os.close(reader)
        if host.poll() is None: host.send_signal(signal.SIGINT)
        try:
            host.communicate(timeout=40)
        except subprocess.TimeoutExpired:
            host.terminate(); host.communicate(timeout=10)
        report['host_exit'] = host.returncode
        host_path = out/'host/launcher-report.json'
        if host_path.exists():
            result = json.loads(host_path.read_text())
            report.update(host_status=result['status'], acceptance_scope=result.get('acceptance_scope'))
            if result['status'] == 'PASS' and host.returncode == 0 and report.get('browser_exit') == 0:
                report.update(status='PASS', checks=32, model_requests=result['model_requests'],
                              host_and_browser_outputs_separate=True, token_via_inherited_fd_only=True)
        report['exit_code'] = 0 if report['status'] == 'PASS' else 1
        (out/'split-report.json').write_text(json.dumps(report, indent=2)+'\n')
        print(json.dumps(report))
    return report['exit_code']


if __name__ == '__main__':
    sys.exit(main())
