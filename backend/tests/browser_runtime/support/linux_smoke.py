#!/usr/bin/env python3
"""Bounded actual-engine local-fixture smoke. No production C-B authority."""
import argparse
import asyncio
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import signal
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

STEPS = ('prerequisites', 'launch', 'navigate', 'screenshot', 'coordinate_input',
         'keyboard_input', 'cleanup')


def write_result(path, result):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(result, indent=2) + '\n')
    os.replace(tmp, path)


def new_result(executable):
    return {
        'scope': 'actual BrowserEngine; controlled C-B authority fixture; synthetic local HTML',
        'environment': {'platform': platform.platform(), 'python': sys.version,
                        'executable': executable, 'browser_version': 'UNKNOWN',
                        'playwright_version': 'UNKNOWN'},
        'steps': {name: {'verdict': 'NOT_RUN'} for name in STEPS},
    }


class FixtureAuthority:
    """Single-process controlled fixture, not the production C-B implementation."""
    def __init__(self, owner):
        self.owner = owner
        self.lock = asyncio.Lock()

    async def execute(self, request, effect=None):
        async with self.lock:
            if request['actor'] != self.owner:
                return {'outcome': 'denied'}, None
            return {'outcome': 'success'}, await effect() if effect else None


def validate_request(request):
    if request['operation'] not in ('input', 'observe', 'close'):
        raise ValueError('unexpected fixture operation')


def validate_result(result, request):
    if result['outcome'] != 'success':
        raise RuntimeError('fixture authority denied operation')


async def run_child(out, executable):
    with tempfile.TemporaryDirectory(prefix='br01-private-') as tmp:
        os.chmod(tmp, 0o700)
        # Playwright creates the Chromium --user-data-dir below Node's TMPDIR.
        # Give it a private, task-specific root without changing HOME.
        for key, sub in (('XDG_CONFIG_HOME', 'config'),
                         ('XDG_CACHE_HOME', 'cache'), ('XDG_DATA_HOME', 'data'),
                         ('XDG_RUNTIME_DIR', 'runtime'),
                         ('PLAYWRIGHT_BROWSERS_PATH', 'playwright-browsers'),
                         ('TMPDIR', 'chrome-profile-root')):
            path = Path(tmp, sub)
            path.mkdir(mode=0o700)
            os.environ[key] = str(path)
        return await run_in_private_dir(out, executable, tmp)


async def run_in_private_dir(out, executable, tmp):
    result = new_result(executable)
    result_path = out / 'result.json'
    def mark(step, verdict, detail=None):
        result['steps'][step] = {'verdict': verdict}
        if detail:
            result['steps'][step]['detail'] = str(detail)
        write_result(result_path, result)

    write_result(result_path, result)
    try:
        result['environment']['playwright_version'] = importlib.metadata.version('playwright')
        if not Path(executable).is_file() or not os.access(executable, os.X_OK):
            raise RuntimeError('browser executable missing or not executable')
        proc = subprocess.run([executable, '--version'], capture_output=True, text=True, timeout=5)
        if proc.returncode:
            raise RuntimeError('browser --version failed: ' + proc.stderr[:500])
        result['environment']['browser_version'] = proc.stdout.strip()
        from adapters.browser_runtime.engine import BrowserEngine, BoundBrowserSession
        mark('prerequisites', 'PASS')
    except Exception as exc:
        mark('prerequisites', 'NOT_RUN', f'{type(exc).__name__}: {exc}')
        return 2

    engine = None
    step = 'launch'
    try:
        fixture = Path(tmp, 'fixture.html')
        fixture.write_text("""<!doctype html><html><body>
<h1 id="label">BR01 synthetic local fixture</h1>
<input id="target" style="position:absolute;left:40px;top:100px;width:240px;height:40px"
 onclick="this.dataset.clicked='yes'" onkeydown="this.dataset.key=event.key">
</body></html>""")
        engine = await BrowserEngine.launch(executable, args=[
            '--disable-background-networking', '--proxy-server=http://127.0.0.1:9',
            '--host-resolver-rules=MAP * ~NOTFOUND'])
        token = 'fixture-owner'
        session = dict(customer_domain='fixture-domain', identity=token,
                       profile_ref='fixture-profile', runtime_instance='fixture-runtime')
        bound = BoundBrowserSession(engine, FixtureAuthority(token), session,
                                    validate_request, validate_result)
        mark(step, 'PASS')
        step = 'navigate'
        await bound.navigate(token, session, fixture.as_uri())
        label = await engine._page.locator('#label').inner_text()
        if label != 'BR01 synthetic local fixture':
            raise AssertionError('fixture label mismatch')
        mark(step, 'PASS')
        step = 'screenshot'
        _, png = await bound.screenshot(token, session)
        if not png.startswith(b'\x89PNG\r\n\x1a\n'):
            raise AssertionError('invalid PNG signature')
        (out / 'screenshot.png').write_bytes(png)
        mark(step, 'PASS')
        step = 'coordinate_input'
        await bound.click(token, session, 100, 120)
        if await engine._page.locator('#target').get_attribute('data-clicked') != 'yes':
            raise AssertionError('coordinate click did not reach fixture input')
        mark(step, 'PASS')
        step = 'keyboard_input'
        await bound.key(token, session, 'A')
        state = await engine._page.locator('#target').evaluate(
            '(el) => ({value: el.value, key: el.dataset.key})')
        if state != {'value': 'A', 'key': 'A'}:
            raise AssertionError(f'keyboard DOM mismatch: {state!r}')
        mark(step, 'PASS')
    except Exception as exc:
        mark(step, 'FAIL', f'{type(exc).__name__}: {exc}')
    finally:
        if engine:
            try:
                await engine.close()
                mark('cleanup', 'PASS')
            except Exception as exc:
                mark('cleanup', 'FAIL', f'{type(exc).__name__}: {exc}')
    return 0 if all(v['verdict'] == 'PASS' for v in result['steps'].values()) else 1


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output-dir', required=True)
    parser.add_argument('--executable', required=True)
    parser.add_argument('--child', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    out = Path(args.output_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    executable = str(Path(args.executable).resolve())
    if args.child:
        return asyncio.run(run_child(out, executable))
    # A fresh private output directory prevents stale evidence from a prior run.
    if any(out.iterdir()):
        print('output directory must be empty', file=sys.stderr)
        return 2
    result_path = out / 'result.json'
    write_result(result_path, new_result(executable))
    child = subprocess.Popen([sys.executable, str(Path(__file__).resolve()),
                              '--output-dir', str(out), '--executable', executable, '--child'],
                             start_new_session=True)
    try:
        code = child.wait(timeout=55)
        if code < 0:
            result = json.loads(result_path.read_text())
            result['supervisor'] = {'verdict': 'FAIL', 'detail': f'child terminated by signal {-code}; cleanup unverified'}
            result['steps']['cleanup'] = {'verdict': 'NOT_RUN', 'detail': 'child terminated; cleanup unverified'}
            write_result(result_path, result)
        return code if code >= 0 else 1
    except subprocess.TimeoutExpired:
        os.killpg(child.pid, signal.SIGKILL)
        child.wait()
        result = json.loads(result_path.read_text())
        result['supervisor'] = {'verdict': 'FAIL', 'detail': '55 second deadline exceeded; process group killed; cleanup unverified'}
        result['steps']['cleanup'] = {'verdict': 'NOT_RUN', 'detail': 'forced timeout; cleanup unverified'}
        write_result(result_path, result)
        return 1


if __name__ == '__main__':
    sys.exit(main())
