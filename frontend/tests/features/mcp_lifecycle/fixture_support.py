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
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if portfile.is_file():
            value = portfile.read_text().splitlines()[0]
            if value.isdecimal():
                return value
            raise RuntimeError('Chrome returned an invalid DevTools port')
        if process.poll() is not None:
            raise RuntimeError('Chrome exited before DevTools became ready; inspect local chrome.log')
        time.sleep(.05)
    raise RuntimeError('Chrome DevTools startup timed out; inspect local chrome.log')
