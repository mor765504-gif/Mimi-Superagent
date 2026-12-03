import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { setTimeout } from 'node:timers/promises';

import { mountWorkspaceLibrary } from '../../../web/features/library/workspace-library.js';
import { mountMimiResourceHost } from '../../../web/shared/dsh_resources/mimi-router.js';
import { createTestDom } from '../v17p_w09/harness.js';

async function until(check) {
  for (let i = 0; i < 100; i++) {
    if (check()) return;
    await setTimeout(5);
  }
  assert.ok(check(), 'Expected Library or preview state did not render');
}

async function setup(t, { pollIntervalMs = 0, seed } = {}) {
  const directory = await fs.mkdtemp(path.join(os.tmpdir(), 'mimi-library-'));
  t.after(() => fs.rm(directory, { recursive: true, force: true }));
  await seed?.(directory);
  const { doc, root } = createTestDom();
  const library = doc.createElement('section');
  library.setAttribute('data-r2-library-view', 'true');
  library.innerHTML = '<button data-act="feed">Fake Zotero research entry</button>';
  const panel = doc.createElement('div');
  panel.id = 'p-body';
  root.append(library, panel);
  const events = new Map();
  const requests = [];
  let view = 'a2';
  const ctx = {
    root,
    fixture: false,
    auth: { authenticated: true, allowed_sessions: ['native-session'] },
    prototype: { get: (key) => key === 'view' ? view : null },
    on(event, listener) {
      if (!events.has(event)) events.set(event, new Set());
      events.get(event).add(listener);
      return () => events.get(event).delete(listener);
    },
    emit(event, payload) {
      for (const listener of events.get(event) || []) listener(payload);
    },
    async http(url) {
      const request = new URL(url, 'http://app.local');
      const operation = request.pathname.split('/').at(-1);
      requests.push(request);
      if (operation === 'library') {
        return { attachments: [{
          session_id: 'native-session', request_key: 'bound-1', message_id: 'user-message',
          status: 'bound', material_ref: { original_name: 'Bound upload.txt', mime: 'text/plain' },
        }] };
      }
      assert.equal(request.searchParams.get('session_id'), 'native-session');
      const relative = request.searchParams.get('path') || '';
      const target = path.join(directory, relative);
      if (operation === 'list') {
        const children = await fs.readdir(target, { withFileTypes: true });
        const entries = await Promise.all(children.map(async (child) => {
          const stat = await fs.stat(path.join(target, child.name));
          return { name: child.name, type: child.isDirectory() ? 'directory' : 'file', size: stat.size, mtime: stat.mtimeMs };
        }));
        return { entries };
      }
      const data = await fs.stat(target).catch((error) => {
        if (error.code === 'ENOENT') throw Object.assign(new Error('File was removed'), { code: 'workspace-file/not-found', status: 404 });
        throw error;
      });
      if (operation === 'stat') return { name: path.basename(target), size: data.size, mime: 'text/plain', binary: false, version: String(data.mtimeMs) };
      if (operation === 'read') return { text: await fs.readFile(target, 'utf8') };
      throw new Error(`Unexpected request ${url}`);
    },
  };
  const controller = mountMimiResourceHost(ctx, { doc, sessionId: 'native-session', pollIntervalMs });
  const unmount = mountWorkspaceLibrary(ctx, { doc, resourceHost: controller, label: String, pollIntervalMs });
  t.after(() => { unmount(); controller.dispose(); });
  return {
    directory, doc, library, panel, requests,
    leave: () => { view = 'mimi'; ctx.emit('shell:view', { id: view }); },
  };
}

test('production Library displays workspace folders and bound materials, with file clicks opening DSH preview', async (t) => {
  const { library, panel, requests } = await setup(t, { seed: async (directory) => {
    await fs.mkdir(path.join(directory, 'reports'));
    await fs.writeFile(path.join(directory, 'reports', '研究 #1.txt'), 'Actual workspace file text');
  } });
  await until(() => library.querySelector('[data-library-directory="reports"]'));
  assert.ok(library.querySelector('[data-key="bound-1"]'));
  assert.equal(library.querySelector('[data-act="feed"]'), null);
  library.querySelector('[data-library-directory="reports"]').click();
  await until(() => library.querySelector('[data-mimi-resource]'));
  const file = library.querySelector('[data-mimi-resource]');
  assert.match(file.getAttribute('data-mimi-resource'), /\/reports\/%E7%A0%94%E7%A9%B6%20%231\.txt$/);
  file.click();
  await until(() => panel.innerHTML.includes('Actual workspace file text'));
  assert.ok(requests.some((url) => url.pathname === '/api/features/attachments/workspace/list' && url.searchParams.get('path') === 'reports'));
});

test('Library polls workspace changes while visible and stops fetching after leaving', async (t) => {
  const { directory, doc, library, panel, requests, leave } = await setup(t, { pollIntervalMs: 10 });
  const file = path.join(directory, 'agent.txt');
  await fs.writeFile(file, 'created');
  const row = () => library.querySelector('[data-mimi-resource]');
  await until(row);
  assert.match(row().textContent, /7 B/);
  row().click();
  await until(() => panel.innerHTML.includes('created'));
  doc.hidden = true;
  doc.dispatchEvent({ type: 'visibilitychange' });
  const before = requests.length;
  await fs.writeFile(file, 'agent modified file');
  await setTimeout(35);
  assert.equal(requests.length, before);
  assert.match(row().textContent, /7 B/);
  doc.hidden = false;
  doc.dispatchEvent({ type: 'visibilitychange' });
  await until(() => row()?.textContent.includes('19 B'));
  await until(() => panel.innerHTML.includes('agent modified file'));
  await fs.unlink(file);
  await until(() => !row());
  await until(() => panel.innerHTML.includes('workspace-file/not-found'));
  leave();
  const listings = () => requests.filter((url) => url.pathname.endsWith('/workspace/list')).length;
  const after = listings();
  await setTimeout(35);
  assert.equal(listings(), after);
});
