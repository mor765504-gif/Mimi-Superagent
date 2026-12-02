import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import readline from 'node:readline';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND_DIR = path.resolve(__dirname, '..');
const REPO_ROOT = path.resolve(FRONTEND_DIR, '..');
const CHROME_BIN = process.env.CHROME_BIN || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const PYTHON_BIN = process.env.MIMI_PYTHON || (fs.existsSync('/Users/jeonchoi/Dev/vnext18-runtime/venv/bin/python3') ? '/Users/jeonchoi/Dev/vnext18-runtime/venv/bin/python3' : 'python3');

const PY_SERVER_SCRIPT = `
import json, sys, tempfile
from pathlib import Path

repo_root = Path(sys.argv[1]).resolve()
for p in (str(repo_root), str(repo_root / "core"), str(repo_root / "frontend")):
    if p not in sys.path:
        sys.path.insert(0, p)

from engineering.parallel_control.contracts import RegisterTask, TaskSpec, Transition
from tools.acceptance.run_vnext18_macos_desktop_acceptance import _start_real_backend
from tools.acceptance.run_vnext18_full_feature_acceptance import _http_json

with tempfile.TemporaryDirectory(prefix="v18-parity-", dir="/tmp") as tmp:
    tmp_path = Path(tmp).resolve()
    mimi_home = tmp_path / "mimi_home"
    mimi_home.mkdir(mode=0o700, parents=True, exist_ok=True)
    ctx = _start_real_backend(repo_root, tmp_path / "server_state", mimi_home)
    ws_host = None
    # Extract ws_host from cleanup closure or inspect app service bindings
    # Wait: run_vnext18_macos_desktop_acceptance binds ws_host into cleanup closure; let's resolve via workshop_control
    try:
        # Transition initial ws-task-1 to READY via the control client on app
        # Locate WorkshopHost instance from cleanup closure
        for cell in (ctx["cleanup"].__closure__ or ()):
            val = cell.cell_contents
            if hasattr(val, "dispatch") and hasattr(val, "run") and hasattr(val, "repo_id"):
                ws_host = val
                break
        assert ws_host is not None, "ws_host not found"
        ws_host.dispatch("transition", Transition(entity_kind="task", entity_id="ws-task-1", state="READY"))
        print(json.dumps({
            "ready": True,
            "app_url": ctx["app_url"],
            "cookie_name": ctx["cookie_name"],
            "session_cookie": ctx["session_cookie"],
            "session_id": ctx["session_id"],
            "repo_id": ws_host.repo_id,
        }), flush=True)
        while True:
            line = sys.stdin.readline()
            if not line:
                break
            line = line.strip()
            if not line:
                continue
            req = json.loads(line)
            op = req.get("op")
            if op == "quit":
                break
            elif op == "dispatch_task":
                tid = str(req["task_id"])
                goal = str(req["goal"])
                ws_host.dispatch("register_task", RegisterTask(task=TaskSpec(
                    task_id=tid,
                    repo_id=ws_host.repo_id,
                    goal=goal,
                    acceptance_refs=("unit", "smoke"),
                    base_sha=ws_host.run.combined_sha,
                    write_set=("src",),
                )))
                ws_host.dispatch("transition", Transition(entity_kind="task", entity_id=tid, state="READY"))
                print(json.dumps({"ok": True, "task_id": tid}), flush=True)
            elif op == "snapshot":
                resp = _http_json(
                    ctx["app_url"],
                    "GET",
                    f"/api/features/workshop_hold_stop/snapshot?repo_id={ws_host.repo_id}",
                    headers={"Cookie": f"{ctx['cookie_name']}={ctx['session_cookie']}"},
                )
                print(json.dumps({"ok": True, "http_status": resp[0], **resp[1]}, ensure_ascii=False), flush=True)
            else:
                print(json.dumps({"ok": False, "error": f"unknown op {op}"}), flush=True)
    finally:
        ctx["cleanup"]()
`;

async function waitFor(fn, { timeoutMs = 10000, intervalMs = 100, label = 'condition' } = {}) {
  const deadline = Date.now() + timeoutMs;
  let lastErr = null;
  while (Date.now() < deadline) {
    try {
      const val = await fn();
      if (val) return val;
    } catch (err) {
      lastErr = err;
    }
    await new Promise(r => setTimeout(r, intervalMs));
  }
  throw new Error(`Timed out waiting for ${label}${lastErr ? ': ' + lastErr.message : ''}`);
}

test('Real Chromium cross-entry same-task parity across Main Window (mimi & c0) and Independent Workshop (?workspace=workshop)', { timeout: 60000 }, async t => {
  if (!fs.existsSync(CHROME_BIN)) {
    t.skip(`Chrome binary missing: ${CHROME_BIN}`);
    return;
  }

  const pyProc = spawn(PYTHON_BIN, ['-c', PY_SERVER_SCRIPT, REPO_ROOT], {
    stdio: ['pipe', 'pipe', 'pipe'],
    env: { ...process.env, PYTHONDONTWRITEBYTECODE: '1' },
  });
  let pyStderr = '';
  pyProc.stderr.on('data', d => { pyStderr += d.toString(); });
  const rl = readline.createInterface({ input: pyProc.stdout });
  const nextPyLine = () => new Promise((resolve, reject) => {
    const onLine = line => { cleanup(); resolve(JSON.parse(line)); };
    const onExit = (code, sig) => { cleanup(); reject(new Error(`Python exited early (${code}/${sig}): ${pyStderr}`)); };
    const cleanup = () => { rl.off('line', onLine); pyProc.off('exit', onExit); };
    rl.once('line', onLine);
    pyProc.once('exit', onExit);
  });
  const pyCmd = async cmd => {
    const p = Promise.race([
      nextPyLine(),
      new Promise((_, rej) => setTimeout(() => rej(new Error(`pyCmd timeout (${cmd.op}): ${pyStderr}`)), 5000)),
    ]);
    pyProc.stdin.write(JSON.stringify(cmd) + '\n');
    return p;
  };

  let chrome = null;
  let tempDir = null;
  t.after(async () => {
    if (chrome) {
      for (const s of [chrome.stdio[3], chrome.stdio[4], chrome.stderr]) {
        try { s?.destroy(); } catch {}
      }
      if (chrome.exitCode === null && chrome.signalCode === null) {
        const exited = new Promise(resolve => chrome.once('exit', resolve));
        try { chrome.kill('SIGKILL'); } catch {}
        await Promise.race([exited, new Promise(r => setTimeout(r, 500))]);
      }
      try { chrome.unref(); } catch {}
    }
    if (tempDir) {
      try { fs.rmSync(tempDir, { recursive: true, force: true, maxRetries: 5, retryDelay: 50 }); } catch {}
    }
    try { pyProc.stdin.write(JSON.stringify({ op: 'quit' }) + '\n'); } catch {}
    try { rl.close(); } catch {}
    for (const s of [pyProc.stdin, pyProc.stdout, pyProc.stderr]) {
      try { s?.destroy(); } catch {}
    }
    if (pyProc.exitCode === null && pyProc.signalCode === null) {
      const pyExited = new Promise(resolve => pyProc.once('exit', resolve));
      try { pyProc.kill('SIGTERM'); } catch {}
      await Promise.race([pyExited, new Promise(r => setTimeout(r, 500))]);
      if (pyProc.exitCode === null && pyProc.signalCode === null) {
        try { pyProc.kill('SIGKILL'); } catch {}
      }
    }
    try { pyProc.unref(); } catch {}
  });

  const stepLog = msg => {
    if (process.env.PARITY_DEBUG === '1') {
      console.error(`[parity ${((Date.now() - t0) / 1000).toFixed(2)}s] ${msg}`);
    }
  };
  const t0 = Date.now();
  const boot = await nextPyLine();
  stepLog('py backend ready');
  assert.equal(boot.ready, true, `Backend boot failed: ${pyStderr}`);

  tempDir = fs.mkdtempSync(path.join(os.tmpdir(), 'v18-parity-chrome-'));

  chrome = spawn(CHROME_BIN, [
    '--headless=new',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-background-networking',
    '--disable-component-update',
    '--disable-sync',
    '--disable-extensions',
    '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',
    '--remote-debugging-pipe',
    `--user-data-dir=${tempDir}/profile`,
    'about:blank',
  ], {
    stdio: ['ignore', 'ignore', 'pipe', 'pipe', 'pipe'],
    env: { ...process.env, TMPDIR: tempDir },
  });
  let chromeStderr = '';
  chrome.stderr.on('data', d => { chromeStderr += d.toString(); });

  let cdpSeq = 0;
  let cdpBuf = '';
  const pendingCdp = new Map();
  chrome.stdio[4].on('data', chunk => {
    cdpBuf += chunk;
    let end;
    while ((end = cdpBuf.indexOf('\0')) >= 0) {
      const raw = cdpBuf.slice(0, end);
      cdpBuf = cdpBuf.slice(end + 1);
      if (!raw) continue;
      const msg = JSON.parse(raw);
      const waiter = pendingCdp.get(msg.id);
      if (waiter) {
        pendingCdp.delete(msg.id);
        if (msg.error) waiter.reject(new Error(JSON.stringify(msg.error)));
        else waiter.resolve(msg.result);
      }
    }
  });
  chrome.on('exit', (code, sig) => {
    for (const w of pendingCdp.values()) w.reject(new Error(`Chrome exited ${code}/${sig}: ${chromeStderr}`));
    pendingCdp.clear();
  });

  const cdp = (method, params = {}, sessionId = undefined) => new Promise((resolve, reject) => {
    const id = ++cdpSeq;
    const timer = setTimeout(() => {
      pendingCdp.delete(id);
      reject(new Error(`CDP timeout: ${method}; ${chromeStderr}`));
    }, 15000);
    pendingCdp.set(id, {
      resolve: val => { clearTimeout(timer); resolve(val); },
      reject: err => { clearTimeout(timer); reject(err); },
    });
    chrome.stdio[3].write(JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) }) + '\0');
  });

  const evalTab = async (sessionId, expression) => {
    const res = await cdp('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true }, sessionId);
    assert.equal(res.exceptionDetails, undefined, JSON.stringify(res.exceptionDetails));
    return res.result?.value;
  };

  // Open Tab A (Main window /) & Tab B (Independent workshop /?workspace=workshop)
  const targetA = await cdp('Target.createTarget', { url: 'about:blank' });
  const { sessionId: tabA } = await cdp('Target.attachToTarget', { targetId: targetA.targetId, flatten: true });
  await cdp('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false }, tabA);
  await cdp('Network.enable', {}, tabA);
  await cdp('Network.setCookie', {
    name: boot.cookie_name,
    value: boot.session_cookie,
    url: boot.app_url,
    path: '/',
  }, tabA);

  const targetB = await cdp('Target.createTarget', { url: 'about:blank' });
  const { sessionId: tabB } = await cdp('Target.attachToTarget', { targetId: targetB.targetId, flatten: true });
  await cdp('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false }, tabB);

  await cdp('Page.navigate', { url: `${boot.app_url}/` }, tabA);
  await cdp('Page.navigate', { url: `${boot.app_url}/?workspace=workshop` }, tabB);

  stepLog('navigated Tab A and Tab B');
  await waitFor(() => evalTab(tabA, 'Boolean(window.ui26?.ready && document.querySelector("#p-body button[data-act=\\"hold\\"][data-id=\\"ws-task-1\\"]"))'), { label: 'Tab A ready in mimi view' });
  stepLog('Tab A ready in mimi view');
  await waitFor(() => evalTab(tabB, 'Boolean(window.ui26?.ready && document.querySelector("#p-body button[data-act=\\"hold\\"][data-id=\\"ws-task-1\\"]"))'), { label: 'Tab B ready in workshop view' });
  stepLog('Tab B ready in workshop view');

  // Dismiss welcome overlay if open
  for (const tab of [tabA, tabB]) {
    await evalTab(tab, `(() => { localStorage.setItem('mimi.overview.dismissed','1'); document.querySelector('#overview-close')?.click(); return true; })()`);
  }

  // 1. Verify initial routing: Tab A clicking 「工坊」 goes to c0 (never g1), and both Tab A (mimi & c0) & Tab B render the exact same console
  const initialMimiView = await evalTab(tabA, 'window.ui26.ctx.prototype.get("view")');
  assert.equal(initialMimiView, 'mimi');
  const mimiHasConsole = await evalTab(tabA, `(() => Boolean(document.querySelector('#p-body [data-u17]') && document.querySelector('#p-body [data-workshop-u18]') && document.querySelector('#p-body [data-act="workshop:refresh"]') && document.querySelector('#p-body button[data-act="hold"][data-id="ws-task-1"]') && document.querySelector('#p-body button[data-act="workshop:resume"][data-id="ws-task-1"]')))()`);
  assert.equal(mimiHasConsole, true, 'Main window mimi view must render unified console');

  await evalTab(tabA, `document.querySelector('#list [data-desktop-nav="workshop"]')?.click() || true`);
  await waitFor(async () => (await evalTab(tabA, 'window.ui26.ctx.prototype.get("view")')) === 'c0', { label: 'Tab A click 工坊 -> c0' });
  assert.equal(await evalTab(tabB, 'window.ui26.ctx.prototype.get("view")'), 'c0');
  const workshopTileId = await evalTab(tabA, `document.querySelector('#list [data-desktop-nav="workshop"]')?.dataset?.id`);
  assert.equal(workshopTileId, 'c0', 'Main window 工坊 nav must point to c0, never g1');

  // 2. Dispatch a fresh task ws-task-parity-2 on backend -> verify both Tab A & Tab B observe it (on dispatch)
  stepLog('step 1 ok; dispatching ws-task-parity-2');
  const dispatched = await pyCmd({ op: 'dispatch_task', task_id: 'ws-task-parity-2', goal: 'Parity 同步验证任务' });
  assert.equal(dispatched.ok, true);
  await evalTab(tabA, `document.querySelector('[data-act="workshop:refresh"]')?.click(); true`);
  await evalTab(tabB, `document.querySelector('[data-act="workshop:refresh"]')?.click(); true`);
  await waitFor(() => evalTab(tabA, `Boolean(document.querySelector('#p-body button[data-act="hold"][data-id="ws-task-parity-2"]') && document.querySelector('#p-body .lane[data-task-id="ws-task-parity-2"]'))`), { label: 'Tab A sees ws-task-parity-2' });
  await waitFor(() => evalTab(tabB, `Boolean(document.querySelector('#p-body button[data-act="hold"][data-id="ws-task-parity-2"]') && document.querySelector('#p-body .lane[data-task-id="ws-task-parity-2"]'))`), { label: 'Tab B sees ws-task-parity-2' });
  stepLog('step 2 ok; triggering redo on ws-task-parity-2');

  // 3. Progress: dispatch attempt on ws-task-parity-2 via Tab A (workshop_redo task:redo with runner_ref) -> starts real attempt & updates stage/progress in BOTH Tab A and Tab B via BroadcastChannel
  const redoStart = await evalTab(tabA, `window.ui26.ctx.dispatch('task:redo', { id: 'ws-task-parity-2', runner_ref: 'worker' })`);
  assert.equal(redoStart?.status, 'started', JSON.stringify(redoStart));
  stepLog('dispatched attempt for ws-task-parity-2 from Tab A: ' + JSON.stringify(redoStart));
  await waitFor(async () => {
    const snap = await pyCmd({ op: 'snapshot' });
    const t2 = (snap.tasks || []).find(x => x.spec?.task_id === 'ws-task-parity-2');
    return Boolean(t2 && t2.current_attempt_id);
  }, { label: 'backend records real attempt for ws-task-parity-2' });
  stepLog('backend recorded attempt for ws-task-parity-2');
  await waitFor(() => evalTab(tabA, `(() => { const l = document.querySelector('#p-body .lane[data-task-id="ws-task-parity-2"]'); return Boolean(l && Number(l.dataset.stageAt) >= 1); })()`), { label: 'Tab A reflects ws-task-parity-2 progress' });
  await waitFor(() => evalTab(tabB, `(() => { const l = document.querySelector('#p-body .lane[data-task-id="ws-task-parity-2"]'); return Boolean(l && Number(l.dataset.stageAt) >= 1); })()`), { label: 'Tab B reflects ws-task-parity-2 progress via sync' });
  stepLog('step 3 ok; holding ws-task-1 in Tab A');

  const isTaskHeld = (snap, taskId) => {
    const t = (snap.tasks || []).find(x => x.spec?.task_id === taskId);
    const h = (snap.holds || []).find(x => x?.task_id === taskId && x?.active === true);
    return Boolean(t?.admission_held === true || h);
  };

  // 4. Pause (先放着) in Tab A (Main Window c0) -> automatically appears in Tab B (Independent Workshop)
  await evalTab(tabA, `(() => {
    const inp = [...document.querySelectorAll('[data-u17-reason]')].find(el => el.dataset.taskId === 'ws-task-1');
    inp.value = '浏览器双端先放着-A2B';
    inp.dispatchEvent(new Event('input', { bubbles: true }));
    document.querySelector('[data-u17] button[data-act="hold"][data-id="ws-task-1"]').click();
    return true;
  })()`);
  await waitFor(async () => isTaskHeld(await pyCmd({ op: 'snapshot' }), 'ws-task-1'), { timeoutMs: 4000, label: 'backend records Hold from Tab A' });
  await waitFor(() => evalTab(tabB, `(document.body?.innerText || '').includes('先放着：') && (document.body?.innerText || '').includes('浏览器双端先放着-A2B')`), { label: 'Tab B receives Hold from Tab A' });
  const heldSnap = await pyCmd({ op: 'snapshot' });
  assert.equal(isTaskHeld(heldSnap, 'ws-task-1'), true);
  stepLog('step 4 ok; resuming ws-task-1 in Tab B');

  // 5. Resume (恢复) in Tab B (Independent Workshop) -> automatically clears in Tab A (both c0 and mimi)
  await evalTab(tabB, `document.querySelector('[data-u17] button[data-act="workshop:resume"][data-id="ws-task-1"]').click()`);
  await waitFor(() => evalTab(tabA, `!(document.body?.innerText || '').includes('浏览器双端先放着-A2B')`), { label: 'Tab A receives Resume from Tab B' });
  const resumedSnap = await pyCmd({ op: 'snapshot' });
  assert.equal(isTaskHeld(resumedSnap, 'ws-task-1'), false);
  stepLog('step 5 ok; reverse hold in Tab B -> resume in Tab A mimi');

  // 6. Reverse parity with Tab A in 秘秘 (mimi): Hold in Tab B (?workspace=workshop) -> observed & Resumed in Tab A (mimi)
  await evalTab(tabA, `document.querySelector('#list [data-desktop-nav="mimi"]')?.click()`);
  await waitFor(async () => (await evalTab(tabA, 'window.ui26.ctx.prototype.get("view")')) === 'mimi', { label: 'Tab A returns to mimi' });
  await evalTab(tabB, `(() => {
    const inp = [...document.querySelectorAll('[data-u17-reason]')].find(el => el.dataset.taskId === 'ws-task-1');
    inp.value = '独立工坊先放着-B2Mimi';
    inp.dispatchEvent(new Event('input', { bubbles: true }));
    document.querySelector('[data-u17] button[data-act="hold"][data-id="ws-task-1"]').click();
    return true;
  })()`);
  await waitFor(() => evalTab(tabA, `(document.body?.innerText || '').includes('先放着：') && (document.body?.innerText || '').includes('独立工坊先放着-B2Mimi')`), { label: 'Tab A (mimi) receives Hold from Tab B' });
  await evalTab(tabA, `document.querySelector('[data-u17] button[data-act="workshop:resume"][data-id="ws-task-1"]').click()`);
  await waitFor(() => evalTab(tabB, `!(document.body?.innerText || '').includes('独立工坊先放着-B2Mimi')`), { label: 'Tab B receives Resume from Tab A (mimi)' });
  const finalSnap = await pyCmd({ op: 'snapshot' });
  assert.equal(isTaskHeld(finalSnap, 'ws-task-1'), false);
  stepLog('step 6 ok; all cross-entry parity checks PASSED');
});
