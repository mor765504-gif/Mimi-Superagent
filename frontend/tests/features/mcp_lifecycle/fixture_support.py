"""Test-only portable executable, source and output selection. No private discovery."""
import os
from pathlib import Path
import shutil
import sys


def chrome_binary():
    explicit = os.environ.get('CHROME_BIN')
    choices = [explicit] if explicit else ['google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser']
    if not explicit and sys.platform == 'darwin':
        choices.append('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')
    for choice in choices:
        found = shutil.which(choice)
        if found and Path(found).is_file() and os.access(found, os.X_OK):
            return str(Path(found).resolve())
    raise RuntimeError('Chrome is required: set CHROME_BIN to an executable or install google-chrome/chromium')


def fixture_roots(script, *, baseline=False):
    repo = Path(script).resolve().parents[4]
    phase = os.environ.get('MCP_PHASE', 'baseline' if baseline else 'candidate')
    if phase not in ('baseline', 'candidate') or (not baseline and phase != 'candidate'):
        raise ValueError('This fixture requires MCP_PHASE=' + ('baseline or candidate' if baseline else 'candidate'))
    ui = Path(os.environ.get('MCP_UI_ROOT', repo/'frontend')).resolve()
    configured = os.environ.get('MCP_BACKEND_ROOT')
    if phase == 'baseline' and not configured:
        raise ValueError('Baseline requires explicit MCP_BACKEND_ROOT; no sibling checkout is inferred')
    # Canonical source keeps Core at repository root. Paired exports keep backend/.
    candidate_backend = repo if (repo/'core/assisthub_core/server.py').is_file() else repo/'backend'
    backend = Path(configured or candidate_backend).resolve()
    if phase == 'candidate' and backend != candidate_backend.resolve():
        raise ValueError('Candidate fixture must use this repository backend')
    for source in (ui/'index.html', ui/'server/app.py', backend/'core/assisthub_core/server.py'):
        if not source.is_file():
            raise ValueError('Missing fixture source: ' + str(source))
    os.environ['D03_BACKEND_ROOT'] = str(backend)
    return repo, ui, backend, phase


def output_directory():
    raw = os.environ.get('MCP_OUT')
    if not raw or not Path(raw).is_absolute():
        raise ValueError('MCP_OUT must be an absolute, new evidence directory')
    out = Path(raw)
    out.mkdir(parents=True, exist_ok=False)
    return out


def wait_devtools(process, portfile, timeout=10):
    import time
    started = time.monotonic()
    deadline = started + timeout
    port_state = 'missing'
    probe = None
    if (os.environ.get('MCP_CHROME_PHASE_PROBE') == '1' and hasattr(process, 'pid')
            and isinstance(getattr(process, 'args', None), (list, tuple))
            and '--user-data-dir=' + str(portfile.parent) in process.args):
        from chrome_startup_probe import StartupProbe
        probe = StartupProbe(process, portfile)
    while time.monotonic() < deadline:
        if probe: probe.observe(time.monotonic() - started)
        if process.poll() is not None:
            break
        try:
            # Chrome may create the file before writing its port. An empty file is
            # still pending, not IndexError or readiness. Read no profile content.
            with portfile.open('rb') as stream:
                value = stream.read(32).split(b'\n', 1)[0]
            port_state = 'empty' if not value else 'invalid'
            if value:
                if value.isdigit() and 1 <= int(value) <= 65535:
                    if probe: probe.finish(time.monotonic() - started, 'ready')
                    return value.decode('ascii')
                if probe: probe.finish(time.monotonic() - started, 'invalid')
                _chrome_failure(process, portfile, code='CHROME_PORT_INVALID',
                                port_state=port_state, started=started, timeout=timeout)
                raise RuntimeError('Chrome returned an invalid DevTools port')
        except FileNotFoundError:
            port_state = 'missing'
        except OSError:
            port_state = 'read_error'
        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(.05, remaining))
    # Check again at the deadline: an exit during the final sleep is an exit,
    # not evidence of a live startup stall. No restart or additional allowance.
    exited = process.poll() is not None
    if probe: probe.finish(time.monotonic() - started, 'exited' if exited else 'timeout')
    _chrome_failure(process, portfile,
                    code='CHROME_EXITED' if exited else 'CHROME_STARTUP_TIMEOUT',
                    port_state=port_state, started=started, timeout=timeout)
    if exited:
        raise RuntimeError('Chrome exited before DevTools became ready; inspect local chrome.log')
    raise RuntimeError('Chrome DevTools startup timed out; inspect local chrome.log')


# Fixed categories only: raw stderr, argv, profile paths and URLs stay private.
_CHROME_STDERR_MARKERS = {
    'sandbox': (b'No usable sandbox', b'Running as root without --no-sandbox', b'Failed to move to new namespace'),
    'profile_lock': (b'ProcessSingleton', b'SingletonLock', b'profile appears to be in use'),
    'devtools_listening': (b'DevTools listening on',),
    'crash': (b'FATAL:', b'Received signal', b'Trace/breakpoint trap'),
    'shared_memory': (b'/dev/shm', b'No space left on device'),
    'dbus': (b'Failed to connect to the bus',),
}


def _chrome_stderr(process, portfile):
    """Sample only the fixture's own log, at most 8KiB; never emit its content."""
    import stat
    result = {'state': 'unavailable', 'size_bytes': 0, 'sampled_bytes': 0, 'markers': []}
    args = getattr(process, 'args', ())
    out = os.environ.get('MCP_OUT')
    # Existing callers own this fresh profile and redirect Chrome stderr to this log.
    if (not isinstance(args, (list, tuple)) or not out or not Path(out).is_absolute()
            or '--user-data-dir=' + str(portfile.parent) not in args):
        return result
    path = Path(out) / 'chrome.log'
    try:
        if path.is_symlink() or path.parent.is_symlink():
            return result
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                return result
            stream.seek(max(0, info.st_size - 8192))
            sample = stream.read(8192)
        result.update(state='sampled', size_bytes=info.st_size, sampled_bytes=len(sample),
                      markers=sorted(name for name, needles in _CHROME_STDERR_MARKERS.items()
                                     if any(needle in sample for needle in needles)))
    except OSError:
        pass
    return result


def _chrome_failure(process, portfile, *, code, port_state, started, timeout):
    import json
    import time
    data = {'code': code, 'phase': 'wait_devtools', 'pid': getattr(process, 'pid', None),
            'returncode': process.poll(), 'port_state': port_state,
            'elapsed_ms': round((time.monotonic() - started) * 1000),
            'timeout_ms': round(timeout * 1000), 'stderr': _chrome_stderr(process, portfile)}
    print('MCP_CHROME_DIAGNOSTIC ' + json.dumps(data, separators=(',', ':')), file=sys.stderr, flush=True)
