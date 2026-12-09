import test from 'node:test';
import assert from 'node:assert/strict';
import { createBlockStore } from '../../../web/shared/genui-state.js';
import { watchMotion, mountLoopMotion } from '../../../web/shared/ui/motion.js';
import renderer, { getRenderer, restoreNativeHistory } from '../../../web/features/gu_renderer/feature.js';

const sliderMarkup = '```mimi-ui\n<Card title="测试"><Slider name="hours" label="时长" min="0" max="100" value="25"/><Choice name="mode" options="轻量|完整" value="轻量"/><Checklist name="todo"><Item>step1</Item></Checklist><Actions><Button turn="用 {hours} {mode}">确定</Button></Actions></Card>\n```';

test('BLK-CODE-03a: native-history restore preserves committed_state=25 and draft=26 at rev 0, then Core PUT + cold core reload yields 26 at rev 1', () => {
  const store = createBlockStore({ localInteraction: true, authoritative: false });
  const core = createBlockStore();
  let seq = 0;
  const feed = (target, name, payload = {}) => target.consume({
    name,
    payload: { session_id: 's1', origin_session_id: 's1', run_id: 'r1', message_id: 'wire-1', seq: ++seq, ...payload }
  });

  // Stream initial markup with default hours=25, without Core PUT.
  const partial = sliderMarkup.slice(0, sliderMarkup.indexOf('<Actions>'));
  feed(store, 'message.started');
  feed(store, 'assistant.delta', { delta: partial });
  const beforeEdit = store.snapshot('s1', 'wire-1');
  assert.equal(beforeEdit.blocks[0].committed_state.hours, 25);
  assert.equal(beforeEdit.blocks[0].state.hours, 25);
  assert.equal(beforeEdit.blocks[0].state_revision, 0);

  // User edits slider 25 -> 26, choice -> 完整, checklist -> [true] as local drafts only.
  store.editControl('s1', 'wire-1', 'ui_0', 'hours', 26);
  store.editControl('s1', 'wire-1', 'ui_0', 'mode', '完整');
  store.editControl('s1', 'wire-1', 'ui_0', 'todo', { index: 0, checked: true });

  const drafted = store.snapshot('s1', 'wire-1');
  assert.equal(drafted.blocks[0].committed_state.hours, 25);
  assert.equal(drafted.blocks[0].committed_state.mode, '轻量');
  assert.deepEqual(drafted.blocks[0].committed_state.__cl.todo, [false]);
  assert.equal(drafted.blocks[0].state.hours, 26);
  assert.equal(drafted.blocks[0].state.mode, '完整');
  assert.deepEqual(drafted.blocks[0].state.__cl.todo, [true]);
  assert.deepEqual(drafted.blocks[0].draft_state, { hours: 26, mode: '完整', todo: [true] });
  assert.equal(drafted.blocks[0].state_revision, 0);

  // History reload via restoreNativeHistory (provenance: 'native-history', blocks: []).
  restoreNativeHistory(store, {
    session_id: 's1',
    messages: [{
      session_id: 's1',
      origin_session_id: 's1',
      run_id: 'r1',
      message_id: null,
      stream_message_id: 'wire-1',
      native_identity: 'pending',
      role: 'assistant',
      content: partial,
    }],
  });

  const afterNativeRestore = store.snapshot('s1', 'wire-1');
  assert.equal(afterNativeRestore.blocks[0].state_revision, 0);
  assert.equal(afterNativeRestore.blocks[0].committed_state.hours, 25, 'committed_state must stay 25, not draft 26');
  assert.equal(afterNativeRestore.blocks[0].committed_state.mode, '轻量');
  assert.deepEqual(afterNativeRestore.blocks[0].committed_state.__cl.todo, [false]);
  assert.equal(afterNativeRestore.blocks[0].state.hours, 26, 'presentation state keeps draft 26');
  assert.deepEqual(afterNativeRestore.blocks[0].draft_state, { hours: 26, mode: '完整', todo: [true] });
  assert.equal(afterNativeRestore.blocks[0].actions_enabled, false);

  const viewAfterHistory = store.controlView('s1', 'wire-1', 'ui_0');
  assert.equal(viewAfterHistory.committed_state.hours, 25);
  assert.deepEqual(viewAfterHistory.draft_state, { hours: 26, mode: '完整', todo: [true] });
  assert.equal(viewAfterHistory.state_revision, 0);

  // Direct native-history or rev-0 core restore carrying a drafted snapshot also cannot clobber committed_state.
  const coldDraftGuard = createBlockStore({ localInteraction: true, authoritative: false });
  const directNative = coldDraftGuard.restore(drafted, { provenance: 'native-history' });
  assert.equal(directNative.blocks[0].committed_state.hours, 25);
  assert.equal(directNative.blocks[0].state.hours, 25);
  const directCoreRev0 = coldDraftGuard.restore(drafted, { provenance: 'core' });
  assert.equal(directCoreRev0.blocks[0].committed_state.hours, 25);
  assert.equal(directCoreRev0.blocks[0].state.hours, 25);

  // Complete stream & bind canonical identity on both Core and frontend stores.
  for (const target of [core, store]) {
    target.consume({ name: 'assistant.completed', payload: { session_id: 's1', origin_session_id: 's1', run_id: 'r1', message_id: 'wire-1', seq: 10, content: sliderMarkup } });
    target.consume({ name: 'run.completed', payload: { session_id: 's1', origin_session_id: 's1', run_id: 'r1', message_id: 'wire-1', seq: 11 } });
    target.bindIdentity({ session_id: 's1', origin_session_id: 's1', run_id: 'r1', stream_message_id: 'wire-1', message_id: 'native-100', native_identity: 'verified' });
  }

  // Late native-history with pending identity cannot downgrade verified identity or clobber committed_state=25.
  restoreNativeHistory(store, {
    session_id: 's1',
    messages: [{
      session_id: 's1',
      origin_session_id: 's1',
      run_id: 'r1',
      message_id: null,
      stream_message_id: 'wire-1',
      native_identity: 'pending',
      role: 'assistant',
      content: sliderMarkup,
    }],
  });
  const afterLateHistory = store.snapshot('s1', 'native-100');
  assert.equal(afterLateHistory.native_identity, 'verified');
  assert.equal(afterLateHistory.message_id, 'native-100');
  assert.equal(afterLateHistory.blocks[0].committed_state.hours, 25);
  assert.equal(afterLateHistory.blocks[0].state.hours, 26);

  // Simulate Core PUT 26 (rev 0 -> 1) and ackDraft on live store.
  const capture = store.captureDraft('s1', 'native-100', 'ui_0');
  core.setControl('s1', 'native-100', 'ui_0', 'hours', 26, 0);
  const confirmed = core.snapshot('s1', 'native-100');
  assert.equal(confirmed.blocks[0].state_revision, 1);
  assert.equal(confirmed.blocks[0].committed_state.hours, 26);

  const ack = store.ackDraft('s1', 'native-100', 'ui_0', { ...capture, edits: capture.edits.filter(e => e.name === 'hours') }, confirmed);
  assert.deepEqual(ack.cleared, ['hours']);
  assert.deepEqual(ack.conflicts, []);
  const afterAck = store.snapshot('s1', 'native-100');
  assert.equal(afterAck.blocks[0].state_revision, 1);
  assert.equal(afterAck.blocks[0].committed_state.hours, 26);
  assert.equal(afterAck.blocks[0].state.hours, 26);
  assert.equal(afterAck.blocks[0].draft_state.hours, undefined);

  // Stale Core read at rev 0 cannot roll back rev 1 or clobber newer draft 27.
  store.editControl('s1', 'native-100', 'ui_0', 'hours', 27);
  const staleCore = beforeEdit;
  staleCore.message_id = 'native-100';
  staleCore.native_identity = 'verified';
  staleCore.content = sliderMarkup;
  staleCore.terminal = 'completed';
  staleCore.final_received = true;
  store.restore(staleCore, { provenance: 'core' });
  const afterStaleCore = store.snapshot('s1', 'native-100');
  assert.equal(afterStaleCore.blocks[0].state_revision, 1);
  assert.equal(afterStaleCore.blocks[0].committed_state.hours, 26);
  assert.equal(afterStaleCore.blocks[0].state.hours, 27);
  assert.equal(afterStaleCore.blocks[0].draft_state.hours, 27);

  // Cold reload with { provenance: 'core' } after Core PUT 26 yields committed=26, state=26, rev=1, zero stale draft.
  const cold = createBlockStore({ localInteraction: true, authoritative: false });
  const coldRestored = cold.restore(confirmed, { provenance: 'core' });
  assert.equal(coldRestored.blocks[0].committed_state.hours, 26);
  assert.equal(coldRestored.blocks[0].state.hours, 26);
  assert.equal(coldRestored.blocks[0].state_revision, 1);
  assert.equal(coldRestored.blocks[0].draft_state, undefined);
  assert.equal(coldRestored.blocks[0].actions_enabled, true);
  assert.deepEqual(cold.controlView('s1', 'native-100', 'ui_0').draft_state, {});
});

// Minimal selector-capable DOM mock tracking attribute mutations.
function createDomEnv() {
  const attributeWrites = [];
  const observers = new Set();
  const ioInstances = new Set();
  const mediaListeners = new Set();
  const docListeners = new Map();

  const media = {
    matches: false,
    addEventListener(type, fn) { if (type === 'change') mediaListeners.add(fn); },
    removeEventListener(type, fn) { if (type === 'change') mediaListeners.delete(fn); },
    dispatchChange(matches) {
      media.matches = matches;
      for (const fn of [...mediaListeners]) fn();
    },
  };

  class MockElement {
    constructor(tagName, attrs = {}, children = []) {
      this.tagName = tagName.toUpperCase();
      this.nodeType = 1;
      this._attrs = new Map(Object.entries(attrs));
      this.children = [];
      this.parentElement = null;
      this.ownerDocument = doc;
      this.isConnected = false;
      this.hidden = this._attrs.has('hidden');
      this.classList = {
        contains: cls => this.className.split(/\s+/).filter(Boolean).includes(cls),
        add: cls => {
          const set = new Set(this.className.split(/\s+/).filter(Boolean));
          set.add(cls);
          this.setAttribute('class', [...set].join(' '));
        },
      };
      this.dataset = new Proxy({}, {
        get: (_, prop) => {
          const attr = 'data-' + String(prop).replace(/[A-Z]/g, c => '-' + c.toLowerCase());
          return this._attrs.get(attr);
        },
        set: (_, prop, val) => {
          const attr = 'data-' + String(prop).replace(/[A-Z]/g, c => '-' + c.toLowerCase());
          this.setAttribute(attr, String(val));
          return true;
        },
      });
      for (const child of children) this.append(child);
    }
    get className() { return this._attrs.get('class') || ''; }
    get childNodes() { return this.children; }
    get firstChild() { return this.children[0] || null; }
    get nextSibling() {
      if (!this.parentElement) return null;
      const idx = this.parentElement.children.indexOf(this);
      return this.parentElement.children[idx + 1] || null;
    }
    append(...nodes) {
      for (const node of nodes) {
        if (typeof node === 'string') continue;
        node.parentElement = this;
        node.setConnected(this.isConnected);
        this.children.push(node);
      }
      notifyObservers([{ type: 'childList', target: this, addedNodes: nodes }]);
    }
    prepend(...nodes) {
      for (let i = nodes.length - 1; i >= 0; i--) {
        const node = nodes[i];
        node.parentElement = this;
        node.setConnected(this.isConnected);
        this.children.unshift(node);
      }
      notifyObservers([{ type: 'childList', target: this, addedNodes: nodes }]);
    }
    insertBefore(node, ref) {
      node.parentElement = this;
      node.setConnected(this.isConnected);
      const idx = ref ? this.children.indexOf(ref) : -1;
      if (idx >= 0) this.children.splice(idx, 0, node);
      else this.children.push(node);
    }
    remove() {
      if (!this.parentElement) return;
      const idx = this.parentElement.children.indexOf(this);
      if (idx >= 0) this.parentElement.children.splice(idx, 1);
      this.parentElement = null;
      this.setConnected(false);
    }
    setConnected(connected) {
      this.isConnected = connected;
      for (const child of this.children) child.setConnected(connected);
    }
    cloneNode() { return new MockElement(this.tagName, Object.fromEntries(this._attrs)); }
    set innerHTML(_) {}
    hasAttribute(name) { return this._attrs.has(name); }
    getAttribute(name) { return this._attrs.get(name) ?? null; }
    get attributes() { return [...this._attrs].map(([name, value]) => ({ name, value })); }
    setAttribute(name, value) {
      attributeWrites.push({ el: this, op: 'setAttribute', name, value: String(value), prev: this._attrs.get(name) ?? null });
      this._attrs.set(name, String(value));
      if (name === 'hidden') this.hidden = true;
      notifyObservers([{ type: 'attributes', target: this, attributeName: name }]);
    }
    removeAttribute(name) {
      attributeWrites.push({ el: this, op: 'removeAttribute', name, prev: this._attrs.get(name) ?? null });
      this._attrs.delete(name);
      if (name === 'hidden') this.hidden = false;
      notifyObservers([{ type: 'attributes', target: this, attributeName: name }]);
    }
    toggleAttribute(name, force) {
      attributeWrites.push({ el: this, op: 'toggleAttribute', name, force, prev: this._attrs.has(name) });
      const next = force === undefined ? !this._attrs.has(name) : Boolean(force);
      if (next) this._attrs.set(name, '');
      else this._attrs.delete(name);
      if (name === 'hidden') this.hidden = next;
      notifyObservers([{ type: 'attributes', target: this, attributeName: name }]);
      return next;
    }
    closest(selector) {
      let cur = this;
      while (cur) {
        if (matchesSimple(cur, selector)) return cur;
        cur = cur.parentElement;
      }
      return null;
    }
    matches(selector) { return matchesSelectorList(this, selector); }
    querySelectorAll(selector) {
      const out = [];
      const walk = node => {
        for (const child of node.children) {
          if (matchesSelectorList(child, selector)) out.push(child);
          walk(child);
        }
      };
      walk(this);
      return out;
    }
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
    addEventListener() {}
    removeEventListener() {}
  }

  function matchesSimple(el, part) {
    if (part === '[inert]') return el.hasAttribute('inert');
    if (part.startsWith('[data-act="') && part.endsWith('"]')) {
      return el.getAttribute('data-act') === part.slice(11, -2);
    }
    if (part === '[data-genui-slot]') return el.hasAttribute('data-genui-slot');
    if (part === '[data-chat-text]') return el.hasAttribute('data-chat-text');
    if (part === '[data-gu-block] > .gu > .gu-card') return false;
    let rest = part;
    const tagMatch = rest.match(/^[a-zA-Z]+/);
    if (tagMatch) {
      if (el.tagName !== tagMatch[0].toUpperCase()) return false;
      rest = rest.slice(tagMatch[0].length);
    }
    const notMatches = [...rest.matchAll(/:not\(\[data-mood="([^"]+)"\]\)/g)];
    for (const m of notMatches) {
      if (el.getAttribute('data-mood') === m[1]) return false;
    }
    rest = rest.replace(/:not\(\[data-mood="[^"]+"\]\)/g, '');
    const attrMatches = [...rest.matchAll(/\[([^=\]]+)="([^"]+)"\]/g)];
    for (const m of attrMatches) {
      if (el.getAttribute(m[1]) !== m[2]) return false;
    }
    rest = rest.replace(/\[[^\]]+\]/g, '');
    const classes = rest.split('.').filter(Boolean);
    return classes.every(c => el.classList.contains(c));
  }

  function matchesSelectorList(el, selectorList) {
    for (const raw of selectorList.split(',')) {
      const sel = raw.trim();
      const parts = sel.split(/\s+/);
      if (parts.length === 1) {
        if (matchesSimple(el, parts[0])) return true;
      } else if (parts.length === 2) {
        if (matchesSimple(el, parts[1])) {
          let p = el.parentElement;
          while (p) {
            if (matchesSimple(p, parts[0])) return true;
            p = p.parentElement;
          }
        }
      }
    }
    return false;
  }

  function notifyObservers(records) {
    for (const obs of observers) {
      const relevant = records.filter(r => {
        for (const reg of obs.registrations) {
          if (r.type === 'attributes') {
            if (reg.options?.attributeFilter && !reg.options.attributeFilter.includes(r.attributeName)) continue;
            if (r.target === reg.target || (reg.options?.subtree && isDescendant(reg.target, r.target))) return true;
          } else if (r.type === 'childList') {
            if (r.target === reg.target || (reg.options?.subtree && isDescendant(reg.target, r.target))) return true;
          }
        }
        return false;
      });
      if (relevant.length) obs.fn(relevant);
    }
  }

  function isDescendant(root, node) {
    let cur = node;
    while (cur) {
      if (cur === root) return true;
      cur = cur.parentElement;
    }
    return false;
  }

  class MockIntersectionObserver {
    constructor(fn) { this.fn = fn; this.observed = new Set(); ioInstances.add(this); }
    observe(el) { this.observed.add(el); }
    unobserve(el) { this.observed.delete(el); }
    disconnect() { this.observed.clear(); ioInstances.delete(this); }
    trigger(entries) { this.fn(entries); }
  }

  class MockMutationObserver {
    constructor(fn) { this.fn = fn; this.registrations = []; }
    observe(target, options) { this.registrations.push({ target, options }); observers.add(this); }
    disconnect() { this.registrations.length = 0; observers.delete(this); }
  }

  const view = {
    matchMedia: () => media,
    IntersectionObserver: MockIntersectionObserver,
    MutationObserver: MockMutationObserver,
  };

  const doc = {
    defaultView: view,
    hidden: false,
    addEventListener(type, fn) {
      const s = docListeners.get(type) || new Set();
      s.add(fn);
      docListeners.set(type, s);
    },
    removeEventListener(type, fn) {
      docListeners.get(type)?.delete(fn);
    },
    dispatchVisibility(hidden) {
      doc.hidden = hidden;
      for (const fn of [...(docListeners.get('visibilitychange') || [])]) fn();
    },
    createElement(tag) { return new MockElement(tag); },
  };

  const body = new MockElement('body');
  body.setConnected(true);
  const root = new MockElement('div', { id: 'app' });
  body.append(root);

  return { MockElement, doc, body, root, media, ioInstances, attributeWrites };
}

test('BLK-CODE-03b: watchMotion avoids redundant data-motion-paused attribute writes when state is unchanged', () => {
  const env = createDomEnv();
  const el = new env.MockElement('div', { class: 'gu-pend' });
  env.root.append(el);

  const changes = [];
  const stop = watchMotion(env.root, '.gu-pend', (target, active) => changes.push({ target, active }));
  const io = [...env.ioInstances][0];

  // Initial reconcile sets data-motion-paused once (paused because intersecting starts false).
  assert.equal(el.hasAttribute('data-motion-paused'), true);
  assert.equal(env.attributeWrites.filter(w => w.el === el).length, 1);

  // Repeating non-intersecting observations or visibility/media/DOM mutations while still paused -> 0 writes.
  env.attributeWrites.length = 0;
  io.trigger([{ target: el, isIntersecting: false, intersectionRatio: 0 }]);
  env.doc.dispatchVisibility(true);
  env.doc.dispatchVisibility(false);
  env.root.append(new env.MockElement('div', { class: 'unrelated' }));
  assert.equal(env.attributeWrites.filter(w => w.el === el).length, 0);

  // Transition to active removes data-motion-paused exactly once.
  io.trigger([{ target: el, isIntersecting: true, intersectionRatio: 1 }]);
  assert.equal(el.hasAttribute('data-motion-paused'), false);
  assert.equal(env.attributeWrites.filter(w => w.el === el).length, 1);

  // Repeated active observations & unrelated DOM mutations -> 0 writes!
  env.attributeWrites.length = 0;
  io.trigger([{ target: el, isIntersecting: true, intersectionRatio: 1 }]);
  env.root.append(new env.MockElement('div', { class: 'delta-message' }));
  env.media.dispatchChange(false);
  assert.equal(env.attributeWrites.filter(w => w.el === el).length, 0);

  // Transition to reduced-motion pauses once; cleanup removes only if present.
  env.media.dispatchChange(true);
  assert.equal(el.hasAttribute('data-motion-paused'), true);
  assert.equal(env.attributeWrites.filter(w => w.el === el).length, 1);

  env.attributeWrites.length = 0;
  env.media.dispatchChange(false);
  assert.equal(el.hasAttribute('data-motion-paused'), false);
  assert.equal(env.attributeWrites.filter(w => w.el === el).length, 1);

  // Stopping while already active (not paused) performs 0 removeAttribute writes.
  env.attributeWrites.length = 0;
  stop();
  assert.equal(env.attributeWrites.filter(w => w.el === el).length, 0);
  assert.deepEqual(changes.map(c => c.active), [false, true, false, true, false]);
});

test('BLK-CODE-03b: mountLoopMotion ignores historical idle/done/sleeping marks while pausing/resuming active loops', () => {
  const env = createDomEnv();
  const idleDot = new env.MockElement('path', { class: 'mark-dot' });
  const idleMark = new env.MockElement('svg', { class: 'av mark', 'data-mood': 'idle' }, [idleDot]);
  const doneDot = new env.MockElement('path', { class: 'mark-dot' });
  const doneMark = new env.MockElement('svg', { class: 'av mark', 'data-mood': 'done' }, [doneDot]);
  const sleepDot = new env.MockElement('path', { class: 'mark-dot' });
  const sleepMark = new env.MockElement('svg', { class: 'av mark', 'data-mood': 'sleeping' }, [sleepDot]);
  const staticRole = new env.MockElement('img', { class: 'role' });

  const workingDot = new env.MockElement('path', { class: 'mark-dot' });
  const workingMark = new env.MockElement('svg', { class: 'av mark', 'data-mood': 'working' }, [workingDot]);
  const writingDot = new env.MockElement('path', { class: 'mark-dot' });
  const writingMark = new env.MockElement('svg', { class: 'av mark', 'data-mood': 'writing' }, [writingDot]);
  const busyRole = new env.MockElement('img', { class: 'role busy' });
  const workingSpinner = new env.MockElement('i');
  const workingRow = new env.MockElement('span', { class: 'working' }, [workingSpinner]);
  const pend = new env.MockElement('div', { class: 'gu-pend' });

  env.root.append(idleMark, doneMark, sleepMark, staticRole, workingMark, writingMark, busyRole, workingRow, pend);

  const stop = mountLoopMotion(env.root);
  const io = [...env.ioInstances][0];

  // Historical/idle/done/sleeping marks and static roles are untouched (0 writes, no attribute).
  for (const settled of [idleDot, doneDot, sleepDot, staticRole]) {
    assert.equal(settled.hasAttribute('data-motion-paused'), false);
    assert.equal(env.attributeWrites.filter(w => w.el === settled).length, 0);
  }

  // Genuine active loop hosts are observed & respond to visibility/inert/media.
  for (const activeEl of [workingDot, writingDot, busyRole, workingSpinner, pend]) {
    assert.equal(activeEl.hasAttribute('data-motion-paused'), true);
  }
  io.trigger([workingDot, writingDot, busyRole, workingSpinner, pend].map(target => ({ target, isIntersecting: true, intersectionRatio: 1 })));
  for (const activeEl of [workingDot, writingDot, busyRole, workingSpinner, pend]) {
    assert.equal(activeEl.hasAttribute('data-motion-paused'), false);
  }

  // Ancestor inert pauses active loops without touching historical marks.
  env.attributeWrites.length = 0;
  env.body.setAttribute('inert', '');
  for (const activeEl of [workingDot, writingDot, busyRole, workingSpinner, pend]) {
    assert.equal(activeEl.hasAttribute('data-motion-paused'), true);
  }
  for (const settled of [idleDot, doneDot, sleepDot, staticRole]) {
    assert.equal(env.attributeWrites.filter(w => w.el === settled).length, 0);
  }

  env.body.removeAttribute('inert');
  for (const activeEl of [workingDot, writingDot, busyRole, workingSpinner, pend]) {
    assert.equal(activeEl.hasAttribute('data-motion-paused'), false);
  }

  // Dynamic transition: working -> idle removes data-motion-paused if paused and stops observing.
  env.attributeWrites.length = 0;
  env.doc.dispatchVisibility(true);
  assert.equal(workingDot.hasAttribute('data-motion-paused'), true);
  workingMark.setAttribute('data-mood', 'idle');
  assert.equal(workingDot.hasAttribute('data-motion-paused'), false);
  env.doc.dispatchVisibility(false);
  assert.equal(workingDot.hasAttribute('data-motion-paused'), false);
  for (const settled of [idleDot, doneDot, sleepDot, staticRole]) {
    assert.equal(env.attributeWrites.filter(w => w.el === settled).length, 0);
  }

  stop();
});

test('BLK-CODE-03b: gu_renderer converges historical App BUTTON.hidden and skips duplicate stable attribute writes', async () => {
  const appContent = '```mimi-ui\n<App height="96"><p>Historical App</p></App>\n```';
  const core = createBlockStore();
  core.consume({ name: 'assistant.completed', payload: { session_id: 's1', origin_session_id: 's1', run_id: 'r-app', message_id: 'wire-app', seq: 1, content: appContent } });
  core.consume({ name: 'run.completed', payload: { session_id: 's1', origin_session_id: 's1', run_id: 'r-app', message_id: 'wire-app', seq: 2 } });
  core.bindIdentity({ session_id: 's1', origin_session_id: 's1', run_id: 'r-app', stream_message_id: 'wire-app', message_id: 'app-native', native_identity: 'verified' });
  const canonical = core.snapshot('s1', 'app-native');

  const writes = [];
  let hiddenState = true;
  const srcButton = {
    get hidden() { return hiddenState; },
    set hidden(v) {
      writes.push({ target: 'button', prop: 'hidden', from: hiddenState, to: Boolean(v) });
      hiddenState = Boolean(v);
    },
  };

  let motionAttr;
  const slotAttrs = new Map([['data-genui-slot', '']]);
  const slot = {
    tagName: 'DIV',
    nodeType: 1,
    childNodes: [],
    dataset: new Proxy({}, {
      get: (_, prop) => slotAttrs.get('data-' + String(prop).replace(/[A-Z]/g, c => '-' + c.toLowerCase())),
      set: (_, prop, val) => {
        const name = 'data-' + String(prop).replace(/[A-Z]/g, c => '-' + c.toLowerCase());
        writes.push({ target: 'slot', attr: name, prev: slotAttrs.get(name), next: String(val) });
        slotAttrs.set(name, String(val));
        motionAttr = String(val);
        return true;
      },
    }),
    get attributes() { return [...slotAttrs].map(([name, value]) => ({ name, value })); },
    hasAttribute: n => slotAttrs.has(n),
    getAttribute: n => slotAttrs.get(n) ?? null,
    setAttribute: (n, v) => {
      writes.push({ target: 'slot', attr: n, prev: slotAttrs.get(n), next: String(v) });
      slotAttrs.set(n, String(v));
    },
    removeAttribute: n => slotAttrs.delete(n),
    cloneNode: () => {
      const cloned = new Map(slotAttrs);
      let inner = '';
      const makeChild = (tag, attrs = {}) => ({
        tagName: tag,
        nodeType: 1,
        dataset: Object.fromEntries(Object.entries(attrs).filter(([k]) => k.startsWith('data-')).map(([k, v]) => [k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase()), v])),
        attributes: Object.entries(attrs).map(([name, value]) => ({ name, value })),
        childNodes: [],
        hasAttribute: n => Object.prototype.hasOwnProperty.call(attrs, n),
        getAttribute: n => attrs[n] ?? null,
        setAttribute: (n, v) => { attrs[n] = String(v); },
        removeAttribute: n => { delete attrs[n]; },
        querySelector: () => null,
        remove() {},
      });
      return {
        tagName: 'DIV',
        nodeType: 1,
        childNodes: [],
        dataset: Object.fromEntries([...cloned].filter(([k]) => k.startsWith('data-')).map(([k, v]) => [k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase()), v])),
        get attributes() { return [...cloned].map(([name, value]) => ({ name, value })); },
        hasAttribute: n => cloned.has(n),
        getAttribute: n => cloned.get(n) ?? null,
        set innerHTML(html) {
          inner = html;
          const stampMatch = html.match(/data-render-stamp="([^"]+)"/);
          const keyMatch = html.match(/data-k="([^"]+)"/);
          this.childNodes = [makeChild('DIV', {
            ...(keyMatch ? { 'data-k': keyMatch[1], 'data-gu-block': keyMatch[1] } : {}),
            ...(stampMatch ? { 'data-render-stamp': stampMatch[1] } : {}),
          })];
        },
        get innerHTML() { return inner; },
      };
    },
    insertBefore(n) { this.childNodes.push(n); },
    append(n) { this.childNodes.push(n); },
    querySelectorAll: () => [],
  };

  const classes = new Set(['bub']);
  const bubble = {
    isConnected: true,
    classList: {
      contains: c => classes.has(c),
      add: c => { writes.push({ target: 'bubble', classAdd: c, existed: classes.has(c) }); classes.add(c); },
    },
    querySelector: sel => sel === '[data-genui-slot]' ? slot : sel === '[data-act="m-src"]' ? srcButton : null,
  };
  const thread = {
    querySelector: sel => sel.includes('app-key') ? bubble : null,
  };

  const frames = [];
  const win = {
    requestAnimationFrame: fn => { frames.push(fn); return frames.length; },
    cancelAnimationFrame() {},
    setTimeout: () => 1,
    clearTimeout() {},
  };
  const doc = { defaultView: win, hidden: false, addEventListener() {}, removeEventListener() {} };
  const messages = [{
    session_id: 's1',
    origin_session_id: 's1',
    run_id: 'r-app',
    message_id: 'app-native',
    stream_message_id: 'wire-app',
    native_identity: 'verified',
    presentation_key: 'app-key',
    id: 'app-key',
    role: 'assistant',
    content: appContent,
  }];
  const values = { THREADS: { mimi: messages }, thread, guHTML: () => '', guSrcHTML: () => '', guPlainText: () => '' };
  const listeners = new Map();
  const ctx = {
    root: { ownerDocument: doc, querySelectorAll: () => [] },
    genuiFlags: { incremental_rendering: true, local_streaming_interaction: true, motion: true },
    http: async () => ({ records: [structuredClone(canonical)] }),
    ui: { toast: () => {} },
    prototype: { get: k => values[k], set: (k, v) => { values[k] = v; }, call: (k, ...a) => values[k]?.(...a) },
    on: (n, fn) => { listeners.set(n, fn); return () => listeners.delete(n); },
    emit: (n, p) => listeners.get(n)?.(p),
  };

  const unmount = renderer.mount(ctx);
  try {
    await new Promise(r => setImmediate(r));
    while (frames.length) frames.shift()(16);

    // After Core history hydration finishes, view-source button immediately converges to hidden=false.
    assert.equal(messages[0].ui.done, true);
    assert.equal(hiddenState, false);
    assert.equal(motionAttr, 'true');
    assert.equal(writes.filter(w => w.target === 'button').length, 1);

    // Re-running restore / patch on already-completed historical App block triggers ZERO redundant writes!
    writes.length = 0;
    getRenderer(ctx).restore(structuredClone(canonical), { provenance: 'core' });
    while (frames.length) frames.shift()(32);
    assert.deepEqual(writes, [], 'already-completed historical block must not emit duplicate button/slot/bubble writes');
  } finally {
    unmount();
  }
});
