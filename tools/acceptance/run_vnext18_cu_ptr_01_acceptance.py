#!/usr/bin/env python3
"""CU-PTR-01 full frame/pixel acceptance harness.

Drives a real authorized Computer Use session against a controlled non-sensitive
HTML fixture via WPEAgentContract (actions.py) + WPENativeDriver + SelkiesStreamManager
+ BrowserHostService + feature.py + Chrome headless preview (mountBrowser + pointer-beam.js).

Writes evidence to:
  /Users/jeonchoi/Dev/vnext18-runtime/acceptance/v18-cu-ptr-01/
  /Users/jeonchoi/Dev/vnext18-runtime/receipts/v18_cu_ptr_01_acceptance.json
"""
from __future__ import annotations

import asyncio
import base64
from copy import deepcopy
from dataclasses import dataclass
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import math
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any
from urllib.request import Request as UrlRequest, urlopen
import uuid

import numpy as np
from PIL import Image
import websockets

REPO_ROOT = Path(__file__).resolve().parents[2]
for p in (str(REPO_ROOT), str(REPO_ROOT / 'core'), str(REPO_ROOT / 'frontend')):
    if p not in sys.path:
        sys.path.insert(0, p)

from assisthub_core import enterprise_contracts as cb
from adapters.browser_runtime.actions import WPEAgentContract
from adapters.browser_runtime.engine import BoundBrowserSession
from adapters.browser_runtime.host import BrowserHostService
from adapters.browser_runtime.selkies_stream import SelkiesStreamManager
from adapters.browser_runtime.takeover import AtomicSessionAuthority
from adapters.browser_runtime.wpe_driver import WPENativeDriver
from server.app import App, Request
from server.features.browser_runtime.feature import register as register_browser_runtime
from server.shared.transport import ApiError

ACCEPTANCE_DIR = Path('/Users/jeonchoi/Dev/vnext18-runtime/acceptance/v18-cu-ptr-01')
RECEIPT_PATH = Path('/Users/jeonchoi/Dev/vnext18-runtime/receipts/v18_cu_ptr_01_acceptance.json')
PIXEL_DIFF_SCRIPT = REPO_ROOT / 'design-system' / 'desktop' / 'pixel_diff.py'
CHROME_BIN = Path('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')

GUEST_WIDTH = 1280
GUEST_HEIGHT = 800

FIXTURE_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>CU-PTR-01 Controlled Fixture</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    width: 1280px; height: 800px; overflow: hidden;
    font-family: -apple-system, BlinkMacSystemFont, sans-serif;
    background: #101726; color: #e2e8f0;
    position: relative;
  }
  .panel {
    position: absolute; left: 48px; top: 48px; width: 1184px; height: 704px;
    background: #172136; border: 1px solid #2d3c5c; border-radius: 16px;
    padding: 28px;
  }
  h1 { font-size: 22px; margin-bottom: 12px; color: #f8fafc; }
  .stats {
    display: flex; gap: 24px; margin-bottom: 24px; font-size: 16px;
    background: #0f172a; padding: 12px 16px; border-radius: 10px;
  }
  #btn-increment {
    position: absolute; left: 200px; top: 200px; width: 180px; height: 56px;
    background: #2563eb; color: #fff; border: 0; border-radius: 10px;
    font-size: 16px; font-weight: 600; cursor: pointer;
  }
  #btn-toggle {
    position: absolute; left: 430px; top: 200px; width: 180px; height: 56px;
    background: #334155; color: #fff; border: 0; border-radius: 10px;
    font-size: 16px; font-weight: 600; cursor: pointer;
  }
  #btn-toggle[data-state="ON"] { background: #059669; }
  #drag-handle {
    position: absolute; left: 200px; top: 340px; width: 140px; height: 72px;
    background: #0284c7; color: #fff; border-radius: 10px;
    display: flex; align-items: center; justify-content: center;
    font-weight: 600; user-select: none; cursor: grab;
  }
  #drop-zone {
    position: absolute; left: 540px; top: 320px; width: 240px; height: 120px;
    background: #0f172a; border: 2px dashed #475569; border-radius: 12px;
    display: flex; align-items: center; justify-content: center;
    font-size: 15px; color: #94a3b8;
  }
  #drop-zone.dropped { border-color: #38bdf8; background: #1e293b; color: #e0f2fe; }
</style>
</head>
<body>
  <div class="panel">
    <h1>CU-PTR-01 Controlled Test Fixture</h1>
    <div class="stats">
      <div>Clicks: <span id="click-count">0</span></div>
      <div>Toggle: <span id="toggle-state">OFF</span></div>
      <div>Drops: <span id="drop-count">0</span></div>
      <div>DropCoords: <span id="drop-coords">none</span></div>
      <div>LastAction: <span id="last-action">init</span></div>
    </div>
    <button id="btn-increment" type="button">Increment Counter</button>
    <button id="btn-toggle" type="button" data-state="OFF">Toggle Switch</button>
    <div id="drag-handle">Drag Item</div>
    <div id="drop-zone">Drop Target</div>
  </div>
<script>
  let clicks = 0;
  let drops = 0;
  let dragging = false;
  const clickEl = document.getElementById('click-count');
  const toggleBtn = document.getElementById('btn-toggle');
  const toggleEl = document.getElementById('toggle-state');
  const dropEl = document.getElementById('drop-count');
  const dropCoordsEl = document.getElementById('drop-coords');
  const lastActionEl = document.getElementById('last-action');
  const handle = document.getElementById('drag-handle');
  const zone = document.getElementById('drop-zone');

  document.getElementById('btn-increment').addEventListener('click', (e) => {
    clicks += 1;
    clickEl.textContent = String(clicks);
    lastActionEl.textContent = `click:${Math.round(e.clientX)},${Math.round(e.clientY)}`;
  });

  toggleBtn.addEventListener('click', () => {
    const next = toggleBtn.dataset.state === 'ON' ? 'OFF' : 'ON';
    toggleBtn.dataset.state = next;
    toggleEl.textContent = next;
    lastActionEl.textContent = `toggle:${next}`;
  });

  handle.addEventListener('mousedown', (e) => {
    dragging = true;
    lastActionEl.textContent = `drag_start:${Math.round(e.clientX)},${Math.round(e.clientY)}`;
  });

  window.addEventListener('mousemove', (e) => {
    if (!dragging) return;
    handle.style.left = `${Math.max(48, Math.min(1040, e.clientX - 70))}px`;
    handle.style.top = `${Math.max(48, Math.min(680, e.clientY - 36))}px`;
  });

  window.addEventListener('mouseup', (e) => {
    if (!dragging) return;
    dragging = false;
    const r = zone.getBoundingClientRect();
    if (e.clientX >= r.left && e.clientX <= r.right && e.clientY >= r.top && e.clientY <= r.bottom) {
      drops += 1;
      dropEl.textContent = String(drops);
      dropCoordsEl.textContent = `${Math.round(e.clientX)},${Math.round(e.clientY)}`;
      zone.classList.add('dropped');
      lastActionEl.textContent = `drop:${Math.round(e.clientX)},${Math.round(e.clientY)}`;
    } else {
      lastActionEl.textContent = `drag_cancel:${Math.round(e.clientX)},${Math.round(e.clientY)}`;
    }
  });
</script>
</body>
</html>
"""

PREVIEW_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>CU-PTR-01 Preview Surface</title>
<style>
  * { box-sizing: border-box; }
  body {
    margin: 0; padding: 16px;
    background: #0b1120; color: #e2e8f0;
    font-family: -apple-system, BlinkMacSystemFont, sans-serif;
  }
  #preview-root {
    position: relative;
    display: flex; flex-wrap: wrap; gap: 8px; align-items: center;
    width: 820px; padding: 12px;
    background: #111827; border: 1px solid #334155; border-radius: 12px;
  }
  #preview-root p { width: 100%; margin: 0 0 6px 0; font-size: 13px; color: #cbd5e1; }
  #preview-root button {
    padding: 5px 10px; border-radius: 6px; border: 1px solid #475569;
    background: #1e293b; color: #f8fafc; font-size: 12px; cursor: pointer;
  }
  #preview-root button:disabled { opacity: 0.45; cursor: default; }
  #preview-root input {
    padding: 4px 8px; border-radius: 6px; border: 1px solid #475569;
    background: #0f172a; color: #f8fafc; width: 120px;
  }
  #preview-root img {
    display: block;
    width: 640px; height: 400px;
    border: 1px solid #334155; border-radius: 6px;
    background: #020617;
  }
</style>
</head>
<body>
  <div id="preview-root"></div>
<script type="module">
  import { createBrowserPort } from '/web/shared/browser_runtime/port.js';
  import { mountBrowser } from '/web/shared/browser_runtime/preview.js';

  const params = new URLSearchParams(location.search);
  const sessionId = params.get('session_id') || 'sess-cu-ptr-accept';

  const http = async (path, opts = {}) => {
    const res = await fetch(path, {
      method: opts.method || 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(opts.body || {}),
    });
    const data = await res.json();
    if (!res.ok) {
      const err = new Error(data.message || data.code || `HTTP ${res.status}`);
      err.status = res.status;
      err.code = data.code;
      throw err;
    }
    return data;
  };

  const root = document.getElementById('preview-root');
  const port = createBrowserPort(http, sessionId);
  const dispose = mountBrowser(root, { port, pointerOptions: { pollMs: 35, autoRefreshMs: 0, preset: 'balanced' } });

  window.__cuPtrControl = {
    root,
    port,
    dispose,
    getOverlay: () => root.__mimiPointerOverlay,
    getDiagnostics: () => root.__mimiPointerOverlay?.getDiagnostics() || null,
    setOverlayVisible: (show) => {
      const c = root.__mimiPointerOverlay?.canvas;
      if (c) c.style.visibility = show ? '' : 'hidden';
    },
    setImgSize: (w, h) => {
      const img = root.querySelector('img');
      if (img) {
        img.style.width = `${w}px`;
        img.style.height = `${h}px`;
        root.__mimiPointerOverlay?.syncBounds();
      }
    },
    getImgRect: () => {
      const img = root.querySelector('img');
      if (!img) return null;
      const r = img.getBoundingClientRect();
      return { left: r.left, top: r.top, width: r.width, height: r.height };
    },
    getImgCursor: () => root.querySelector('img')?.style?.cursor || '',
    openPreview: () => root.children[1].click(),
    refreshFrame: () => root.children[3].click(),
    takeControl: () => root.children[4].click(),
    releaseControl: () => root.children[5].click(),
    clickImgAtGuest: (gx, gy, vw = 1280, vh = 800) => {
      const img = root.querySelector('img');
      const r = img.getBoundingClientRect();
      const clientX = r.left + (gx * r.width) / vw;
      const clientY = r.top + (gy * r.height) / vh;
      img.dispatchEvent(new MouseEvent('click', { bubbles: true, clientX, clientY }));
    },
  };
</script>
</body>
</html>
"""


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('127.0.0.1', 0))
        return int(s.getsockname()[1])


class CdpSession:
    """Minimal async CDP WebSocket client bound to a single event loop."""

    def __init__(self, ws_url: str) -> None:
        self.ws_url = ws_url
        self._ws = None
        self._seq = 0
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._reader_task: asyncio.Task[None] | None = None

    async def connect(self) -> None:
        self._ws = await websockets.connect(self.ws_url, max_size=32 * 1024 * 1024)
        self._reader_task = asyncio.create_task(self._read_loop())

    async def _read_loop(self) -> None:
        assert self._ws is not None
        try:
            async for raw in self._ws:
                msg = json.loads(raw)
                msg_id = msg.get('id')
                if msg_id is not None and msg_id in self._pending:
                    fut = self._pending.pop(msg_id)
                    if not fut.done():
                        if 'error' in msg:
                            fut.set_exception(RuntimeError(str(msg['error'])))
                        else:
                            fut.set_result(msg.get('result') or {})
        except Exception as exc:
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(exc)
            self._pending.clear()

    async def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        assert self._ws is not None
        self._seq += 1
        cid = self._seq
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[cid] = fut
        await self._ws.send(json.dumps({'id': cid, 'method': method, 'params': params or {}}))
        return await asyncio.wait_for(fut, timeout=15.0)

    async def evaluate(self, expression: str) -> Any:
        res = await self.call(
            'Runtime.evaluate',
            {'expression': expression, 'returnByValue': True, 'awaitPromise': True},
        )
        if 'exceptionDetails' in res:
            raise RuntimeError(f'JS evaluate error: {res["exceptionDetails"]}')
        return res.get('result', {}).get('value')

    async def screenshot_png(self) -> bytes:
        res = await self.call('Page.captureScreenshot', {'format': 'png'})
        return base64.b64decode(res['data'])

    async def close(self) -> None:
        if self._reader_task is not None:
            self._reader_task.cancel()
            try:
                await self._reader_task
            except BaseException:
                pass
        if self._ws is not None:
            await self._ws.close()


class ChromeGuestWPEBackend:
    """WPEBackendProtocol implementation driving the controlled HTML fixture in Chrome."""

    def __init__(self, cdp: CdpSession) -> None:
        self.cdp = cdp
        self.viewport = {'width': GUEST_WIDTH, 'height': GUEST_HEIGHT}
        self._url = 'about:blank'
        self._window_id = 1

    async def prepare(self, *, environment, session_id, profile_dir, viewport, wpe_platform) -> dict[str, Any]:
        self.viewport = dict(viewport)
        await self.cdp.call(
            'Emulation.setDeviceMetricsOverride',
            {
                'width': int(self.viewport['width']),
                'height': int(self.viewport['height']),
                'deviceScaleFactor': 1,
                'mobile': False,
            },
        )
        return {
            'engine_family': 'wpe-webkit',
            'wpe_version': '2.54.3',
            'wpe_platform': wpe_platform,
            'atspi_available': True,
            'gpu_accel': False,
            'window_id': self._window_id,
            'cdp_enabled': False,
        }

    async def navigate(self, url: str) -> dict[str, Any]:
        await self.cdp.call('Page.navigate', {'url': url})
        await asyncio.sleep(0.25)
        self._url = url
        self._window_id += 1
        title = await self.cdp.evaluate('document.title')
        return {'url': self._url, 'title': str(title or ''), 'window_id': self._window_id}

    async def screenshot(self) -> bytes:
        return await self.cdp.screenshot_png()

    async def observe_tree(self) -> dict[str, Any]:
        data = await self.cdp.evaluate(
            """(() => ({
                url: location.href,
                title: document.title,
                clicks: document.getElementById('click-count')?.textContent || '0',
                toggle: document.getElementById('toggle-state')?.textContent || 'OFF',
                drops: document.getElementById('drop-count')?.textContent || '0',
                dropCoords: document.getElementById('drop-coords')?.textContent || 'none',
                lastAction: document.getElementById('last-action')?.textContent || '',
            }))()"""
        )
        elements = [
            {'role': 'text', 'name': 'click-count', 'value': str(data['clicks']), 'bounds': [0, 0, 100, 20]},
            {'role': 'text', 'name': 'toggle-state', 'value': str(data['toggle']), 'bounds': [0, 0, 100, 20]},
            {'role': 'text', 'name': 'drop-count', 'value': str(data['drops']), 'bounds': [0, 0, 100, 20]},
            {'role': 'text', 'name': 'drop-coords', 'value': str(data['dropCoords']), 'bounds': [0, 0, 100, 20]},
            {'role': 'text', 'name': 'last-action', 'value': str(data['lastAction']), 'bounds': [0, 0, 100, 20]},
        ]
        return {
            'url': self._url,
            'title': str(data.get('title') or ''),
            'atspi_available': True,
            'elements': elements,
        }

    async def move(self, x: float, y: float) -> dict[str, Any]:
        await self.cdp.call('Input.dispatchMouseEvent', {'type': 'mouseMoved', 'x': float(x), 'y': float(y)})
        return {'moved': [float(x), float(y)]}

    async def mouse_down(self, x: float, y: float, *, button: str = 'left') -> dict[str, Any]:
        await self.cdp.call('Input.dispatchMouseEvent', {'type': 'mouseMoved', 'x': float(x), 'y': float(y)})
        await self.cdp.call(
            'Input.dispatchMouseEvent',
            {'type': 'mousePressed', 'x': float(x), 'y': float(y), 'button': button, 'clickCount': 1},
        )
        return {'down': [float(x), float(y)], 'button': button}

    async def mouse_up(self, x: float, y: float, *, button: str = 'left') -> dict[str, Any]:
        await self.cdp.call('Input.dispatchMouseEvent', {'type': 'mouseMoved', 'x': float(x), 'y': float(y)})
        await self.cdp.call(
            'Input.dispatchMouseEvent',
            {'type': 'mouseReleased', 'x': float(x), 'y': float(y), 'button': button, 'clickCount': 1},
        )
        return {'up': [float(x), float(y)], 'button': button}

    async def drag(self, x1: float, y1: float, x2: float, y2: float) -> dict[str, Any]:
        await self.mouse_down(x1, y1)
        for step in range(1, 5):
            t = step / 4.0
            await self.move(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t)
            await asyncio.sleep(0.02)
        await self.mouse_up(x2, y2)
        return {'dragged': [[x1, y1], [x2, y2]]}

    async def click(self, x: float, y: float) -> dict[str, Any]:
        await self.cdp.call('Input.dispatchMouseEvent', {'type': 'mouseMoved', 'x': float(x), 'y': float(y)})
        await self.cdp.call(
            'Input.dispatchMouseEvent',
            {'type': 'mousePressed', 'x': float(x), 'y': float(y), 'button': 'left', 'clickCount': 1},
        )
        await self.cdp.call(
            'Input.dispatchMouseEvent',
            {'type': 'mouseReleased', 'x': float(x), 'y': float(y), 'button': 'left', 'clickCount': 1},
        )
        await asyncio.sleep(0.03)
        return {'clicked': [float(x), float(y)]}

    async def key(self, key: str) -> dict[str, Any]:
        return {'key': key}

    async def type_text(self, text: str) -> dict[str, Any]:
        return {'typed_len': len(text)}

    async def scroll(self, dx: int, dy: int) -> dict[str, Any]:
        return {'dx': dx, 'dy': dy}

    async def current_url(self) -> str:
        return self._url

    async def window_info(self) -> dict[str, Any]:
        return {
            'window_id': self._window_id,
            'title': 'CU-PTR-01 Controlled Fixture',
            'url': self._url,
            'viewport': dict(self.viewport),
            'wpe_platform': 'headless',
        }

    async def close(self) -> None:
        return None


def start_local_http_server(app: App) -> tuple[ThreadingHTTPServer, int]:
    web_root = REPO_ROOT / 'frontend' / 'web'

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send(self, status: int, content_type: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            from urllib.parse import parse_qs, urlparse
            from server.app import Response
            parsed = urlparse(self.path)
            path = parsed.path
            if path == '/fixture.html':
                self._send(200, 'text/html; charset=utf-8', FIXTURE_HTML.encode('utf-8'))
                return
            if path == '/preview.html':
                self._send(200, 'text/html; charset=utf-8', PREVIEW_HTML.encode('utf-8'))
                return
            if path.startswith('/web/'):
                rel = path[len('/web/'):]
                target = (web_root / rel).resolve()
                if not str(target).startswith(str(web_root.resolve())) or not target.is_file():
                    self._send(404, 'text/plain; charset=utf-8', b'not found')
                    return
                ctype = 'application/javascript; charset=utf-8' if target.suffix in ('.js', '.mjs') else 'text/plain; charset=utf-8'
                self._send(200, ctype, target.read_bytes())
                return
            if path.startswith('/api/features/browser_runtime/'):
                query = parse_qs(parsed.query)
                try:
                    status, payload = app.handle(Request('GET', path, query, dict(self.headers), {}))
                except ApiError as err:
                    self._send(err.status, 'application/json', json.dumps(err.payload()).encode('utf-8'))
                    return
                if isinstance(payload, Response):
                    self.send_response(payload.status)
                    self.send_header('Content-Type', payload.content_type)
                    self.send_header('Cache-Control', 'no-store')
                    self.end_headers()
                    body = payload.body
                    if isinstance(body, (bytes, bytearray)):
                        self.wfile.write(body)
                    else:
                        for chunk in body:
                            try:
                                self.wfile.write(chunk if isinstance(chunk, (bytes, bytearray)) else str(chunk).encode('utf-8'))
                                self.wfile.flush()
                            except (BrokenPipeError, ConnectionResetError, OSError):
                                break
                    return
                self._send(status, 'application/json', json.dumps(payload).encode('utf-8'))
                return
            self._send(404, 'text/plain; charset=utf-8', b'not found')

        def do_POST(self) -> None:
            path = self.path.split('?', 1)[0]
            length = int(self.headers.get('Content-Length') or 0)
            raw = self.rfile.read(length) if length > 0 else b'{}'
            try:
                body = json.loads(raw.decode('utf-8'))
            except Exception:
                self._send(400, 'application/json', json.dumps({'code': 'BROWSER_BAD_REQUEST'}).encode('utf-8'))
                return
            try:
                status, payload = app.handle(Request('POST', path, {}, dict(self.headers), body))
                self._send(status, 'application/json', json.dumps(payload).encode('utf-8'))
            except ApiError as err:
                self._send(err.status, 'application/json', json.dumps(err.payload()).encode('utf-8'))

    srv = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    port = int(srv.server_address[1])
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, port


def run_pixel_diff(ref: Path, cand: Path, out_dir: Path, *, regions: dict[str, list[int]] | None = None, diagnostic: bool = False, expected_frames: int | None = None) -> dict[str, Any]:
    cmd = [sys.executable, str(PIXEL_DIFF_SCRIPT), str(ref), str(cand), '--out', str(out_dir)]
    reg_file: Path | None = None
    if regions:
        reg_file = out_dir.parent / f'{out_dir.name}_regions.json'
        reg_file.write_text(json.dumps(regions, indent=2), encoding='utf-8')
        cmd.extend(['--regions', str(reg_file)])
    if diagnostic:
        cmd.append('--diagnostic')
    if expected_frames is not None:
        cmd.extend(['--expected-frames', str(expected_frames)])
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    report_path = out_dir / 'report.json'
    report = json.loads(report_path.read_text(encoding='utf-8')) if report_path.is_file() else {}
    return {'returncode': proc.returncode, 'stdout': proc.stdout.strip(), 'stderr': proc.stderr.strip(), 'report': report, 'out_dir': str(out_dir)}


def measure_rendered_hotspot(baseline_png: Path, candidate_png: Path, img_rect: dict[str, float], expected_canvas_xy: dict[str, float], dpr: float = 1.0) -> dict[str, Any]:
    """Measure the luminous pointer hotspot centroid directly from lossless RGBA pixels."""
    a = np.asarray(Image.open(baseline_png).convert('RGBA'), dtype=np.int16)
    b = np.asarray(Image.open(candidate_png).convert('RGBA'), dtype=np.int16)
    diff = np.max(np.abs(b - a), axis=2)

    x0 = max(0, int(round(img_rect['left'] * dpr)))
    y0 = max(0, int(round(img_rect['top'] * dpr)))
    x1 = min(diff.shape[1], int(round((img_rect['left'] + img_rect['width']) * dpr)))
    y1 = min(diff.shape[0], int(round((img_rect['top'] + img_rect['height']) * dpr)))
    roi = diff[y0:y1, x0:x1]
    peak = int(roi.max()) if roi.size else 0
    if peak < 25:
        return {'detected': False, 'peak_delta': peak, 'error_px': None}

    # Focus on pure-white hotspot core pixels (>= 85% of peak delta) to isolate hotspot from outer bloom/tail
    ys, xs = np.nonzero(roi >= max(25, int(peak * 0.85)))
    cx_phys = float(xs.mean()) + x0
    cy_phys = float(ys.mean()) + y0
    measured_css_x = cx_phys / dpr - img_rect['left']
    measured_css_y = cy_phys / dpr - img_rect['top']
    err = math.hypot(measured_css_x - expected_canvas_xy['x'], measured_css_y - expected_canvas_xy['y'])
    return {
        'detected': True,
        'peak_delta': peak,
        'core_pixel_count': int(len(xs)),
        'expected_canvas_css': {'x': round(expected_canvas_xy['x'], 2), 'y': round(expected_canvas_xy['y'], 2)},
        'measured_canvas_css': {'x': round(measured_css_x, 2), 'y': round(measured_css_y, 2)},
        'error_css_px': round(err, 2),
    }


def save_webp(png_paths: list[Path], out_webp: Path, *, duration_ms: int = 180) -> dict[str, Any]:
    frames = [Image.open(p).convert('RGBA') for p in png_paths]
    out_webp.parent.mkdir(parents=True, exist_ok=True)
    frames[0].save(
        out_webp,
        format='WEBP',
        save_all=True,
        append_images=frames[1:],
        duration=duration_ms,
        loop=0,
        lossless=True,
    )
    return {
        'path': str(out_webp),
        'frame_count': len(frames),
        'duration_ms_per_frame': duration_ms,
        'sha256': sha256_file(out_webp),
        'size_bytes': out_webp.stat().st_size,
    }


def main() -> int:
    if not CHROME_BIN.is_file():
        raise RuntimeError(f'Google Chrome binary not found at {CHROME_BIN}')

    if ACCEPTANCE_DIR.exists():
        shutil.rmtree(ACCEPTANCE_DIR)
    ACCEPTANCE_DIR.mkdir(parents=True, exist_ok=True)
    RECEIPT_PATH.parent.mkdir(parents=True, exist_ok=True)

    frames_session_dir = ACCEPTANCE_DIR / 'frames' / 'session'
    frames_session_dir.mkdir(parents=True, exist_ok=True)
    videos_dir = ACCEPTANCE_DIR / 'videos'
    videos_dir.mkdir(parents=True, exist_ok=True)
    diffs_dir = ACCEPTANCE_DIR / 'pixel_diff'
    diffs_dir.mkdir(parents=True, exist_ok=True)

    loop = asyncio.new_event_loop()
    loop_thread = threading.Thread(target=loop.run_forever, daemon=True)
    loop_thread.start()

    def run_on_loop(coro):
        return asyncio.run_coroutine_threadsafe(coro, loop).result(30)

    chrome_procs: list[subprocess.Popen[bytes]] = []
    srv: ThreadingHTTPServer | None = None
    temp_root = Path(tempfile.mkdtemp(prefix='cu_ptr_01_'))
    guest_cdp: CdpSession | None = None
    preview_cdp: CdpSession | None = None

    def launch_chrome_instance(name: str, win_size: str) -> str:
        cdp_port = free_port()
        profile_dir = temp_root / f'chrome_{name}'
        profile_dir.mkdir(parents=True, exist_ok=True)
        proc = subprocess.Popen(
            [
                str(CHROME_BIN),
                '--headless=new',
                f'--remote-debugging-port={cdp_port}',
                f'--user-data-dir={profile_dir}',
                '--no-first-run',
                '--no-default-browser-check',
                '--disable-gpu',
                f'--window-size={win_size}',
                'about:blank',
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        chrome_procs.append(proc)
        deadline = time.time() + 15.0
        while time.time() < deadline:
            try:
                with urlopen(f'http://127.0.0.1:{cdp_port}/json/list', timeout=1.0) as resp:
                    targets = [t for t in json.loads(resp.read().decode('utf-8')) if t.get('type') == 'page']
                if targets:
                    return targets[0]['webSocketDebuggerUrl']
            except Exception:
                time.sleep(0.15)
        raise RuntimeError(f'Chrome CDP ({name}) failed to start')

    try:
        guest_ws = launch_chrome_instance('guest', '1280,800')
        preview_ws = launch_chrome_instance('preview', '960,720')

        async def _connect_tabs():
            g = CdpSession(guest_ws)
            p = CdpSession(preview_ws)
            await g.connect()
            await p.connect()
            await g.call('Page.enable')
            await p.call('Page.enable')
            await g.call('Runtime.enable')
            await p.call('Runtime.enable')
            await p.call('Emulation.setDeviceMetricsOverride', {'width': 960, 'height': 720, 'deviceScaleFactor': 1, 'mobile': False})
            return g, p

        guest_cdp, preview_cdp = run_on_loop(_connect_tabs())

        # Wire real WPE driver + WPEAgentContract + BrowserHostService + feature.py
        session_id = 'sess-cu-ptr-accept'
        ws_dir = temp_root / 'workspace'
        ho_dir = temp_root / 'handoff'
        ws_dir.mkdir(parents=True, exist_ok=True)
        ho_dir.mkdir(parents=True, exist_ok=True)
        env_desc = {
            'environment_id': 'env:vm:lima-cu-ptr-accept',
            'node_id': 'node:local',
            'session_id': session_id,
            'lease_id': f'lease:{session_id}',
            'kind': 'vm',
            'provider': 'lima',
            'os': 'linux',
            'arch': 'arm64',
            'capabilities': ['shell', 'files', 'browser', 'gui'],
            'lifecycle_state': 'running',
            'workspace_root': str(ws_dir),
            'handoff_dir': str(ho_dir),
        }

        backend = ChromeGuestWPEBackend(guest_cdp)
        driver = WPENativeDriver(
            environment=env_desc,
            backend=backend,
            session_id=session_id,
            profile_dir=temp_root / 'wpe_prof',
            viewport={'width': GUEST_WIDTH, 'height': GUEST_HEIGHT},
        )
        streams = SelkiesStreamManager(is_vz_guest=True)
        streams.open_stream(
            session_id=session_id,
            environment_id=env_desc['environment_id'],
            profile_dir=str(temp_root / 'wpe_prof'),
            mode='normal',
            input_owner='agent',
        )
        contract = WPEAgentContract(driver, streams=streams)

        async def _setup_host():
            await driver.start()
            tok = lambda s: f'opaque:{s:032x}'
            ref = {
                'customer_domain': tok(1),
                'identity': tok(2),
                'profile_ref': tok(3),
                'runtime_instance': tok(4),
                'generation': 1,
                'control_owner': tok(2),
            }
            authority = AtomicSessionAuthority(ref, driver, cb.validate_cb_operational_request, cb.validate_cb_result, cb.CB_VERSION)
            bound = BoundBrowserSession(driver, authority, ref, cb.validate_cb_operational_request, cb.validate_cb_result)
            svc = BrowserHostService(loop, lambda **_kw: True, streams=streams, handoffs=contract.handoffs)
            await svc.register(
                principal='accept-user',
                profile='default',
                session_id=session_id,
                reference=ref,
                bound=bound,
                authority=authority,
                viewport={'width': GUEST_WIDTH, 'height': GUEST_HEIGHT},
                close_callback=driver.close,
                environment=env_desc,
            )
            return svc

        host_svc = run_on_loop(_setup_host())
        app = App(services={'browser_runtime': host_svc})
        app.auth_provider = lambda _r: {
            'authenticated': True,
            'principal': 'accept-user',
            'profile': 'default',
            'allowed_sessions': [session_id],
        }
        register_browser_runtime(app)

        srv, http_port = start_local_http_server(app)
        fixture_url = f'http://127.0.0.1:{http_port}/fixture.html'
        preview_url = f'http://127.0.0.1:{http_port}/preview.html?session_id={session_id}'

        # Navigate guest via WPEAgentContract.act('navigate')
        nav_res = run_on_loop(contract.act('navigate', {'url': fixture_url}))
        assert nav_res['ok'], f'navigate failed: {nav_res}'

        # Read authoritative element centers from guest DOM
        elem_centers = run_on_loop(guest_cdp.evaluate(
            """(() => {
                const center = id => {
                    const r = document.getElementById(id).getBoundingClientRect();
                    return [Math.round(r.left + r.width / 2), Math.round(r.top + r.height / 2)];
                };
                return {
                    inc: center('btn-increment'),
                    tog: center('btn-toggle'),
                    drag: center('drag-handle'),
                    drop: center('drop-zone'),
                };
            })()"""
        ))
        inc_x, inc_y = elem_centers['inc']
        tog_x, tog_y = elem_centers['tog']
        drag_x, drag_y = elem_centers['drag']
        drop_x, drop_y = elem_centers['drop']

        # Open preview page in Chrome Tab 2 and click Open preview
        async def _open_preview():
            await preview_cdp.call('Page.navigate', {'url': preview_url})
            await asyncio.sleep(0.3)
            await preview_cdp.evaluate('window.__cuPtrControl.openPreview()')
            for _ in range(40):
                await asyncio.sleep(0.08)
                rect = await preview_cdp.evaluate('window.__cuPtrControl.getImgRect()')
                diag = await preview_cdp.evaluate('window.__cuPtrControl.getDiagnostics()')
                opened = await preview_cdp.evaluate(
                    'Boolean(!window.__cuPtrControl.root.children[2].disabled && window.__cuPtrControl.root.querySelector("img")?.getAttribute("src"))'
                )
                if rect and rect['width'] > 0 and diag and diag.get('mounted') and opened:
                    return rect, diag
            raise RuntimeError('preview failed to open')

        img_rect, open_diag = run_on_loop(_open_preview())

        session_frames: list[Path] = []
        frame_records: list[dict[str, Any]] = []
        hotspot_measurements: list[dict[str, Any]] = []

        async def capture_session_frame(label: str, expected_guest_xy: tuple[float, float] | None = None, dpr: float = 1.0, dest_dir: Path = frames_session_dir, seq_list: list[Path] = session_frames) -> tuple[Path, dict[str, Any]]:
            await asyncio.sleep(0.06)
            diag = await preview_cdp.evaluate('window.__cuPtrControl.getDiagnostics()')
            cur_rect = await preview_cdp.evaluate('window.__cuPtrControl.getImgRect()')
            cursor_css = await preview_cdp.evaluate('window.__cuPtrControl.getImgCursor()')
            png_bytes = await preview_cdp.screenshot_png()
            out_path = dest_dir / f'{len(seq_list):06d}.png'
            out_path.write_bytes(png_bytes)
            seq_list.append(out_path)
            rec = {
                'index': len(seq_list) - 1,
                'label': label,
                'file': str(out_path),
                'sha256': sha256_file(out_path),
                'cursor_css': cursor_css,
                'diagnostics': diag,
                'img_rect': cur_rect,
                'timestamp_ms': int(time.time() * 1000),
            }
            if expected_guest_xy is not None and cur_rect:
                rec['expected_guest_xy'] = {'x': expected_guest_xy[0], 'y': expected_guest_xy[1]}
                rec['expected_canvas_xy'] = {
                    'x': expected_guest_xy[0] * cur_rect['width'] / GUEST_WIDTH,
                    'y': expected_guest_xy[1] * cur_rect['height'] / GUEST_HEIGHT,
                }
            frame_records.append(rec)
            return out_path, rec

        # Capture clean baseline frame with pointer overlay hidden (for pixel_diff & hotspot centroid)
        run_on_loop(preview_cdp.evaluate('window.__cuPtrControl.setOverlayVisible(false)'))
        baseline_png = ACCEPTANCE_DIR / 'baseline_no_pointer.png'
        baseline_png.write_bytes(run_on_loop(preview_cdp.screenshot_png()))
        run_on_loop(preview_cdp.evaluate('window.__cuPtrControl.setOverlayVisible(true)'))

        # Restore pointer polling for State 1: agent_move
        state_verdicts: dict[str, Any] = {}
        move_waypoints = [(160, 140), (220, 185), (280, 230), (inc_x, inc_y)]
        move_frames: list[Path] = []
        for idx, (gx, gy) in enumerate(move_waypoints):
            res = run_on_loop(contract.act('move', {'x': gx, 'y': gy, 'action_id': f'mv-{idx}'}, verify_readback=False))
            assert res['ok']
            if idx == len(move_waypoints) - 1:
                run_on_loop(asyncio.sleep(0.16))
            fp, rec = run_on_loop(capture_session_frame(f'agent_move_{idx}', (gx, gy)))
            move_frames.append(fp)
            if idx == len(move_waypoints) - 1:
                hm = measure_rendered_hotspot(baseline_png, fp, rec['img_rect'], rec['expected_canvas_xy'])
                hotspot_measurements.append({'label': rec['label'], **hm})
                assert hm['detected'] and hm['error_css_px'] <= 3.5, f'hotspot mismatch on move: {hm} diag={rec["diagnostics"]}'
        state_verdicts['agent_move'] = {
            'passed': True,
            'cursor_css': frame_records[-1]['cursor_css'],
            'guest_cursor_suppressed': frame_records[-1]['diagnostics']['cursorSuppressed'],
            'hotspot': hotspot_measurements[-1],
        }

        # State 2: agent_click_or_drag (real click on #btn-increment + #btn-toggle + real drag #drag-handle -> #drop-zone)
        ck1 = run_on_loop(contract.act('click', {'x': inc_x, 'y': inc_y, 'action_id': 'ck-inc-1'}))
        assert ck1['ok']
        click_fp, click_rec = run_on_loop(capture_session_frame('agent_click_increment', (inc_x, inc_y)))
        # preview.js auto-refreshes the guest frame on confirmed click (mutating HUD text), so capture clean same-frame baseline with overlay hidden
        run_on_loop(preview_cdp.evaluate('window.__cuPtrControl.setOverlayVisible(false)'))
        baseline_click_png = ACCEPTANCE_DIR / 'baseline_click_no_pointer.png'
        baseline_click_png.write_bytes(run_on_loop(preview_cdp.screenshot_png()))
        run_on_loop(preview_cdp.evaluate('window.__cuPtrControl.setOverlayVisible(true)'))
        hm_ck = measure_rendered_hotspot(baseline_click_png, click_fp, click_rec['img_rect'], click_rec['expected_canvas_xy'])
        hotspot_measurements.append({'label': click_rec['label'], **hm_ck})
        assert hm_ck['detected'] and hm_ck['error_css_px'] <= 3.5, f'hotspot mismatch on click: {hm_ck}'
        run_on_loop(preview_cdp.evaluate('window.__cuPtrControl.refreshFrame()'))
        run_on_loop(asyncio.sleep(0.1))

        ck2 = run_on_loop(contract.act('click', {'x': tog_x, 'y': tog_y, 'action_id': 'ck-tog-1'}))
        assert ck2['ok']
        ver_after_clicks = run_on_loop(contract.verify(expected_text='ON'))
        assert ver_after_clicks['ok'], f'toggle verify failed: {ver_after_clicks}'

        # Drag from #drag-handle center to #drop-zone center
        run_on_loop(contract.act('mouse_down', {'x': drag_x, 'y': drag_y, 'action_id': 'dg-start'}, verify_readback=False))
        drag_start_fp, _ = run_on_loop(capture_session_frame('agent_drag_start', (drag_x, drag_y)))
        run_on_loop(contract.act('move', {'x': (drag_x + drop_x) / 2.0, 'y': (drag_y + drop_y) / 2.0, 'action_id': 'dg-mid'}, verify_readback=False))
        drag_mid_fp, drag_mid_rec = run_on_loop(capture_session_frame('agent_drag_move', ((drag_x + drop_x) / 2.0, (drag_y + drop_y) / 2.0)))
        assert drag_mid_rec['diagnostics']['dragging'] is True, f'expected dragging=True during drag_move: {drag_mid_rec["diagnostics"]}'
        run_on_loop(contract.act('mouse_up', {'x': drop_x, 'y': drop_y, 'action_id': 'dg-end'}))
        run_on_loop(preview_cdp.evaluate('window.__cuPtrControl.refreshFrame()'))
        drag_end_fp, _ = run_on_loop(capture_session_frame('agent_drag_end', (drop_x, drop_y)))

        dom_after_agent = run_on_loop(backend.observe_tree())
        dom_vals = {el['name']: el['value'] for el in dom_after_agent['elements']}
        assert dom_vals['click-count'] == '1', f'expected click-count=1, got {dom_vals}'
        assert dom_vals['toggle-state'] == 'ON', f'expected toggle=ON, got {dom_vals}'
        assert dom_vals['drop-count'] == '1', f'expected drop-count=1, got {dom_vals}'
        state_verdicts['agent_click_or_drag'] = {
            'passed': True,
            'dom_mutations_verified': dom_vals,
            'dragging_state_verified': True,
            'hotspot': hm_ck,
        }

        # Capture updated baseline without pointer overlay after fixture DOM updated
        run_on_loop(preview_cdp.evaluate('window.__cuPtrControl.setOverlayVisible(false)'))
        baseline_post_drag = ACCEPTANCE_DIR / 'baseline_post_drag_no_pointer.png'
        baseline_post_drag.write_bytes(run_on_loop(preview_cdp.screenshot_png()))
        run_on_loop(preview_cdp.evaluate('window.__cuPtrControl.setOverlayVisible(true)'))

        # State 3: agent_stationary + lossless self-repeatability check
        run_on_loop(contract.act('stationary', {}, verify_readback=False))
        run_on_loop(asyncio.sleep(0.28))
        stat_fp_1, stat_rec_1 = run_on_loop(capture_session_frame('agent_stationary_1', (drop_x, drop_y)))
        run_on_loop(asyncio.sleep(0.12))
        stat_fp_2, stat_rec_2 = run_on_loop(capture_session_frame('agent_stationary_2', (drop_x, drop_y)))
        assert stat_rec_1['diagnostics']['q'] == 0, stat_rec_1['diagnostics']
        assert stat_rec_2['diagnostics']['q'] == 0, stat_rec_2['diagnostics']
        assert stat_rec_1['diagnostics']['rearSupportPx'] == 0, stat_rec_1['diagnostics']
        assert stat_rec_2['diagnostics']['rearSupportPx'] == 0, stat_rec_2['diagnostics']
        hm_stat = measure_rendered_hotspot(baseline_post_drag, stat_fp_1, stat_rec_1['img_rect'], stat_rec_1['expected_canvas_xy'])
        hotspot_measurements.append({'label': 'agent_stationary_1', **hm_stat})
        assert hm_stat['detected'] and hm_stat['error_css_px'] <= 3.0, f'stationary hotspot mismatch: {hm_stat}'

        # Lossless self-repeatability via pixel_diff.py (must be PIXEL_EXACT, 0 changed pixels!)
        repeat_diff = run_pixel_diff(stat_fp_1, stat_fp_2, diffs_dir / '01_stationary_self_repeatability')
        assert repeat_diff['returncode'] == 0 and repeat_diff['report']['status'] == 'PIXEL_EXACT', repeat_diff
        state_verdicts['agent_stationary'] = {
            'passed': True,
            'q': 0,
            'rear_support_px': 0,
            'zero_drift_pixel_exact': repeat_diff['report']['changed_pixels_total'] == 0,
            'hotspot': hm_stat,
        }

        # State 4: human_takeover (beam removed immediately, normal cursor active, human click mutates DOM)
        run_on_loop(preview_cdp.evaluate('window.__cuPtrControl.takeControl()'))
        for _ in range(30):
            run_on_loop(asyncio.sleep(0.08))
            take_ready = run_on_loop(preview_cdp.evaluate('!window.__cuPtrControl.root.children[5].disabled && window.__cuPtrControl.root.children[0].textContent.includes("Controlled by you")'))
            if take_ready:
                break
        run_on_loop(preview_cdp.evaluate('window.__cuPtrControl.refreshFrame()'))
        run_on_loop(asyncio.sleep(0.2))
        take_fp, take_rec = run_on_loop(capture_session_frame('human_takeover'))
        assert take_rec['diagnostics']['visible'] is False
        assert take_rec['diagnostics']['cursorSuppressed'] is False
        assert take_rec['cursor_css'] == ''
        # Perform actual human click via Chrome mouse event on preview <img> onto #btn-increment
        human_click_xy = run_on_loop(preview_cdp.evaluate(
            f"""(() => {{
                const img = window.__cuPtrControl.root.querySelector('img');
                const r = img.getBoundingClientRect();
                return {{ x: r.left + ({inc_x} * r.width) / {GUEST_WIDTH}, y: r.top + ({inc_y} * r.height) / {GUEST_HEIGHT} }};
            }})()"""
        ))
        async def _human_click():
            await preview_cdp.call('Input.dispatchMouseEvent', {'type': 'mouseMoved', 'x': human_click_xy['x'], 'y': human_click_xy['y']})
            await preview_cdp.call('Input.dispatchMouseEvent', {'type': 'mousePressed', 'x': human_click_xy['x'], 'y': human_click_xy['y'], 'button': 'left', 'clickCount': 1})
            await preview_cdp.call('Input.dispatchMouseEvent', {'type': 'mouseReleased', 'x': human_click_xy['x'], 'y': human_click_xy['y'], 'button': 'left', 'clickCount': 1})
        run_on_loop(_human_click())
        dom_after_human = {}
        for _ in range(40):
            run_on_loop(asyncio.sleep(0.1))
            dom_after_human = {el['name']: el['value'] for el in run_on_loop(backend.observe_tree())['elements']}
            if dom_after_human.get('click-count') == '2':
                break
        if dom_after_human.get('click-count') != '2':
            diag_click = run_on_loop(preview_cdp.evaluate(
                f"""(() => {{
                    const img = window.__cuPtrControl.root.querySelector('img');
                    const r = img.getBoundingClientRect();
                    const hit = document.elementFromPoint({human_click_xy['x']}, {human_click_xy['y']});
                    return {{
                        xy: {json.dumps(human_click_xy)},
                        rect: {{ left: r.left, top: r.top, width: r.width, height: r.height }},
                        hitTag: hit?.tagName,
                        heading: window.__cuPtrControl.root.children[0].textContent,
                        refreshDisabled: window.__cuPtrControl.root.children[3].disabled,
                    }};
                }})()"""
            ))
            raise AssertionError(f'human click failed: {dom_after_human}, preview_diag={diag_click}')
        state_verdicts['human_takeover'] = {
            'passed': True,
            'beam_visible': False,
            'cursor_restored_empty': take_rec['cursor_css'] == '',
            'human_click_count': dom_after_human['click-count'],
        }

        # State 5: return_to_agent (requires matching generation & zero history replay)
        run_on_loop(preview_cdp.evaluate('window.__cuPtrControl.releaseControl()'))
        for _ in range(30):
            run_on_loop(asyncio.sleep(0.08))
            rel_ready = run_on_loop(preview_cdp.evaluate('!window.__cuPtrControl.root.children[4].disabled && window.__cuPtrControl.root.children[0].textContent.includes("Controlled by agent")'))
            if rel_ready:
                break
        run_on_loop(contract.act('move', {'x': 920, 'y': 220, 'action_id': 'ret-mv-1'}, verify_readback=False))
        run_on_loop(asyncio.sleep(0.12))
        ret_fp, ret_rec = run_on_loop(capture_session_frame('return_to_agent', (920, 220)))
        assert ret_rec['diagnostics']['visible'] is True
        assert ret_rec['diagnostics']['generation'] == 3
        assert ret_rec['diagnostics']['cursorSuppressed'] is True
        assert ret_rec['diagnostics']['observedHistorySamples'] == 1, ret_rec['diagnostics']
        assert ret_rec['diagnostics']['ignoredInterpolation'] == 0, ret_rec['diagnostics']
        state_verdicts['return_to_agent'] = {
            'passed': True,
            'generation': ret_rec['diagnostics']['generation'],
            'observed_history_samples_no_replay': ret_rec['diagnostics']['observedHistorySamples'],
        }

        # State 6: pause_stop_disconnect_stale_background
        tok = streams.get_reconnect_token(session_id)
        streams.disconnect(session_id, reason='acceptance_disconnect_test')
        run_on_loop(asyncio.sleep(0.18))
        disc_fp, disc_rec = run_on_loop(capture_session_frame('disconnect_cleared'))
        assert disc_rec['diagnostics']['visible'] is False
        assert disc_rec['diagnostics']['cursorSuppressed'] is False
        streams.reconnect(session_id, reconnect_token=tok)
        run_on_loop(asyncio.sleep(0.1))
        state_verdicts['pause_stop_disconnect_stale_background'] = {
            'passed': True,
            'cleared_on_disconnect': not disc_rec['diagnostics']['visible'],
            'cursor_restored': disc_rec['cursor_css'] == '',
        }

        # State 7: reduced_motion (real Chrome prefers-reduced-motion media emulation)
        # Re-open preview cleanly after disconnect/reconnect so pointer stream re-subscribes
        run_on_loop(preview_cdp.call('Emulation.setEmulatedMedia', {'features': [{'name': 'prefers-reduced-motion', 'value': 'reduce'}]}))
        run_on_loop(preview_cdp.evaluate('window.__cuPtrControl.root.children[2].click()'))
        run_on_loop(asyncio.sleep(0.12))
        run_on_loop(preview_cdp.evaluate('window.__cuPtrControl.openPreview()'))
        for _ in range(30):
            run_on_loop(asyncio.sleep(0.08))
            reopened = run_on_loop(preview_cdp.evaluate('!window.__cuPtrControl.root.children[2].disabled'))
            if reopened:
                break
        run_on_loop(contract.act('move', {'x': 520, 'y': 320, 'action_id': 'rm-mv-1'}, verify_readback=False))
        run_on_loop(asyncio.sleep(0.14))
        rm_fp, rm_rec = run_on_loop(capture_session_frame('reduced_motion', (520, 320)))
        assert rm_rec['diagnostics']['reducedMotion'] is True
        assert rm_rec['diagnostics']['q'] == 0, rm_rec['diagnostics']
        assert rm_rec['diagnostics']['visible'] is True
        run_on_loop(preview_cdp.call('Emulation.setEmulatedMedia', {'features': []}))
        state_verdicts['reduced_motion'] = {
            'passed': True,
            'reduced_motion': True,
            'q': 0,
            'marker_visible': True,
        }

        # State 8: normal_and_performance_modes + resize/DPR scaling
        streams.switch_mode(session_id, 'performance')
        run_on_loop(contract.act('move', {'x': 640, 'y': 380, 'action_id': 'perf-mv-1'}, verify_readback=False))
        run_on_loop(asyncio.sleep(0.12))
        perf_fp, perf_rec = run_on_loop(capture_session_frame('performance_mode_v45', (640, 380)))
        assert perf_rec['diagnostics']['mode'] == 'performance', perf_rec['diagnostics']
        assert perf_rec['diagnostics']['opticalModel'] == 'v4.5-continuous-sweep-05', perf_rec['diagnostics']
        assert perf_rec['diagnostics']['degraded'] is False, perf_rec['diagnostics']
        assert perf_rec['diagnostics']['reducedEffectsFallback'] is False, perf_rec['diagnostics']

        # Resize preview img to 480x300 + DPR=2 (stored in dedicated dpr2 sequence to preserve lossless native dimensions)
        dpr2_dir = ACCEPTANCE_DIR / 'frames' / 'dpr2'
        dpr2_dir.mkdir(parents=True, exist_ok=True)
        dpr2_frames: list[Path] = []
        streams.switch_mode(session_id, 'normal')
        run_on_loop(preview_cdp.call('Emulation.setDeviceMetricsOverride', {'width': 960, 'height': 720, 'deviceScaleFactor': 2, 'mobile': False}))
        run_on_loop(preview_cdp.evaluate('window.__cuPtrControl.setImgSize(480, 300)'))
        run_on_loop(contract.act('move', {'x': 640, 'y': 400, 'action_id': 'dpr2-mv-1'}, verify_readback=False))
        run_on_loop(asyncio.sleep(0.18))
        dpr_fp, dpr_rec = run_on_loop(capture_session_frame('resize_480x300_dpr2', (640, 400), dpr=2.0, dest_dir=dpr2_dir, seq_list=dpr2_frames))
        assert dpr_rec['diagnostics']['dpr'] == 2, dpr_rec['diagnostics']
        assert abs(dpr_rec['diagnostics']['canvasPos']['x'] - 240.0) <= 1.0, dpr_rec['diagnostics']
        assert abs(dpr_rec['diagnostics']['canvasPos']['y'] - 150.0) <= 1.0, dpr_rec['diagnostics']
        dpr2_video = save_webp(dpr2_frames, videos_dir / 'cu_ptr_01_dpr2_resize.webp', duration_ms=220)
        # Restore 1x 640x400 for candidate preset captures
        run_on_loop(preview_cdp.call('Emulation.setDeviceMetricsOverride', {'width': 960, 'height': 720, 'deviceScaleFactor': 1, 'mobile': False}))
        run_on_loop(preview_cdp.evaluate('window.__cuPtrControl.setImgSize(640, 400)'))
        state_verdicts['normal_and_performance_modes'] = {
            'passed': True,
            'optical_model': 'v4.5-continuous-sweep-05',
            'performance_mode_zero_degradation': True,
            'resize_dpr2_verified': True,
            'dpr2_frame_sha256': dpr_rec['sha256'],
        }

        # Candidate Presets (FROZEN_SWEEP05_AUTHORITY): balanced, crisp_halo, compact_stream
        preset_videos: dict[str, Any] = {}
        preset_key_frames: dict[str, Path] = {}
        preset_sweep = [(260, 200), (420, 250), (580, 300), (620, 320)]
        for preset_id in ('balanced', 'crisp_halo', 'compact_stream'):
            pdir = ACCEPTANCE_DIR / 'frames' / f'preset_{preset_id}'
            pdir.mkdir(parents=True, exist_ok=True)
            p_paths: list[Path] = []
            run_on_loop(preview_cdp.evaluate(f'window.__cuPtrControl.getOverlay().setPreset({json.dumps(preset_id)})'))
            for step_i, (gx, gy) in enumerate(preset_sweep):
                act_name = 'click' if step_i == len(preset_sweep) - 1 else 'move'
                run_on_loop(contract.act(act_name, {'x': gx, 'y': gy, 'action_id': f'{preset_id}-{step_i}'}, verify_readback=False))
                fp, _ = run_on_loop(capture_session_frame(f'preset_{preset_id}_{step_i}', (gx, gy), dest_dir=pdir, seq_list=p_paths))
            preset_key_frames[preset_id] = p_paths[2]
            preset_videos[preset_id] = save_webp(p_paths, videos_dir / f'cu_ptr_01_preset_{preset_id}.webp', duration_ms=220)

        full_video = save_webp(session_frames, videos_dir / 'cu_ptr_01_full_session.webp', duration_ms=220)

        # Run pixel_diff.py diagnostics with ROI regions around the preview <img> surface
        ir = frame_records[0]['img_rect']
        img_roi = [
            int(round(ir['left'])),
            int(round(ir['top'])),
            int(round(ir['left'] + ir['width'])),
            int(round(ir['top'] + ir['height'])),
        ]
        # Note: heading text changes on takeover; isolate canvas img ROI + full frame diagnostics
        pixel_diff_reports = {
            'stationary_self_repeatability': repeat_diff['report'],
            'move_vs_baseline_diagnostic': run_pixel_diff(
                baseline_png, move_frames[-1], diffs_dir / '02_move_vs_baseline', regions={'img_surface': img_roi}, diagnostic=True
            )['report'],
            'click_vs_stationary_diagnostic': run_pixel_diff(
                stat_fp_1, click_fp, diffs_dir / '03_click_vs_stationary', regions={'img_surface': img_roi}, diagnostic=True
            )['report'],
            'takeover_vs_baseline_diagnostic': run_pixel_diff(
                baseline_post_drag, take_fp, diffs_dir / '04_takeover_vs_baseline', regions={'img_surface': img_roi}, diagnostic=True
            )['report'],
            'preset_crisp_halo_vs_balanced': run_pixel_diff(
                preset_key_frames['balanced'], preset_key_frames['crisp_halo'], diffs_dir / '05_crisp_halo_vs_balanced', regions={'img_surface': img_roi}, diagnostic=True
            )['report'],
            'preset_compact_stream_vs_balanced': run_pixel_diff(
                preset_key_frames['balanced'], preset_key_frames['compact_stream'], diffs_dir / '06_compact_stream_vs_balanced', regions={'img_surface': img_roi}, diagnostic=True
            )['report'],
        }

        def _git_sha() -> str:
            try:
                return subprocess.check_output(
                    ['git', 'rev-parse', 'HEAD'], cwd=str(REPO_ROOT), text=True
                ).strip()
            except Exception:
                return 'unknown'

        receipt = {
            'schema': 'cu-ptr-01-acceptance/1',
            'gate_id': 'CU-PTR-01',
            'candidate_sha': _git_sha(),
            'optical_model': 'v4.5-continuous-sweep-05',
            'calibration_status': 'FROZEN_SWEEP05_AUTHORITY',
            'light_surface_status': 'WAIT_USER_VISUAL_CONFIRM',
            'waiting_user_confirmation': True,
            'independent_from_workshop_beam': True,
            'session_id': session_id,
            'guest_viewport': {'width': GUEST_WIDTH, 'height': GUEST_HEIGHT},
            'states_verified': state_verdicts,
            'all_8_states_passed': all(v['passed'] for v in state_verdicts.values()),
            'hotspot_measurements': hotspot_measurements,
            'videos': {
                'full_session': full_video,
                'dpr2_resize': dpr2_video,
                'presets': preset_videos,
            },
            'pixel_diff_reports': pixel_diff_reports,
            'frame_count_session': len(session_frames),
            'frames': frame_records,
            'acceptance_dir': str(ACCEPTANCE_DIR),
        }
        RECEIPT_PATH.write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
        print(json.dumps({
            'status': 'CANDIDATE_EVIDENCE_READY',
            'calibration_status': receipt['calibration_status'],
            'waiting_user_confirmation': receipt['waiting_user_confirmation'],
            'all_8_states_passed': receipt['all_8_states_passed'],
            'frame_count_session': receipt['frame_count_session'],
            'self_repeatability': repeat_diff['report']['status'],
            'hotspot_errors_css_px': [h.get('error_css_px') for h in hotspot_measurements],
            'receipt': str(RECEIPT_PATH),
        }))
        return 0
    finally:
        if guest_cdp is not None:
            try:
                run_on_loop(guest_cdp.close())
            except Exception:
                pass
        if preview_cdp is not None:
            try:
                run_on_loop(preview_cdp.close())
            except Exception:
                pass
        if srv is not None:
            srv.shutdown()
            srv.server_close()
        for proc in chrome_procs:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        loop.call_soon_threadsafe(loop.stop)
        loop_thread.join(timeout=5)
        loop.close()
        shutil.rmtree(temp_root, ignore_errors=True)


if __name__ == '__main__':
    raise SystemExit(main())
