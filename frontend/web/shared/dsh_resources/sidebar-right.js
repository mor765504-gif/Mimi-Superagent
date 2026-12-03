// Ported from @deepseek-ai/dsh-client-ui-sidebar-right (MIT License, Copyright (c) 2026 DeepSeek)
// Pinned upstream commit: 841f76d3c51966375ebed9b25512ebce4ac02079

import {
  EMPTY_HISTORY,
  activeDockPaneId,
  createInitialState,
  dockPaneIds,
  findContentTab,
  findHostContentTab,
  findTabPane,
  getPane,
  planCloseTab,
  planFocusTab,
  planOpenContent,
  planSetExpanded,
  planSetMode,
  planSplitPane,
  record,
} from './dockkit.js';
import { COMPAT_RESOURCE_SCHEMES, createSnapshotStore } from './resources.js';

function isResourceAddress(address) {
  if (typeof address !== 'string') return false;
  try {
    const scheme = new URL(address).protocol.replace(/:$/, '').toLowerCase();
    return COMPAT_RESOURCE_SCHEMES.has(scheme);
  } catch {
    return false;
  }
}

function globToRegExp(pattern) {
  const escaped = String(pattern || '*')
    .replace(/[.+^${}()|[\]\\]/g, '\\$&')
    .replace(/\*\*/g, '\0GLOBSTAR\0')
    .replace(/\*/g, '[^/]*')
    .replace(/\0GLOBSTAR\0/g, '.*')
    .replace(/\?/g, '.');
  return new RegExp(`^${escaped}$`, 'i');
}

export class SidebarRightTabRegistry {
  constructor() {
    this.definitions = new Map();
    this.listeners = new Set();
  }

  register(definition) {
    if (!definition || typeof definition.kind !== 'string') {
      throw new Error('sidebarRight: tab definition requires kind');
    }
    if (this.definitions.has(definition.kind)) {
      throw new Error(`sidebarRight: duplicate tab kind "${definition.kind}"`);
    }
    this.definitions.set(definition.kind, definition);
    this._publish();
    let active = true;
    return () => {
      if (!active) return;
      active = false;
      this.definitions.delete(definition.kind);
      this._publish();
    };
  }

  get(kind) {
    return this.definitions.get(kind);
  }

  claim(address, explicitKind) {
    if (explicitKind !== undefined) {
      const def = this.definitions.get(explicitKind);
      if (!def) throw new Error(`sidebarRight: unknown tab kind "${explicitKind}"`);
      if (typeof def.canOpen === 'function' && !def.canOpen(address)) {
        throw new Error(`sidebarRight: "${explicitKind}" cannot open "${address}"`);
      }
      return {
        kind: def.kind,
        contentId: typeof def.contentId === 'function' ? def.contentId(address) : address,
        title: typeof def.title === 'function' ? def.title(address) : address,
      };
    }

    const candidates = [...this.definitions.values()]
      .map((def, order) => ({
        def,
        order,
        band: def.band === 'extension' ? 2 : def.band === 'builtin' ? 1 : 0,
      }))
      .sort((a, b) => b.band - a.band || a.order - b.order);

    for (const { def } of candidates) {
      const patterns = Array.isArray(def.patterns) ? def.patterns : (def.pattern ? [def.pattern] : ['*']);
      const matched = patterns.some((p) => (p instanceof RegExp ? p.test(address) : globToRegExp(p).test(address)));
      if (!matched) continue;
      if (typeof def.canOpen === 'function' && !def.canOpen(address)) continue;
      return {
        kind: def.kind,
        contentId: typeof def.contentId === 'function' ? def.contentId(address) : address,
        title: typeof def.title === 'function' ? def.title(address) : address,
      };
    }
    throw new Error(`sidebarRight: no registered tab type claims "${address}"`);
  }

  subscribe(listener) {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  }

  _publish() {
    for (const fn of [...this.listeners]) {
      try { fn(); } catch {}
    }
  }
}

export class TabDomain {
  constructor(pin) {
    this.pin = pin;
    this.occurrences = new Map();
  }

  _key(sessionId, tabId) {
    return `${sessionId}\0${tabId}`;
  }

  ensure(sessionId, tabId) {
    const key = this._key(sessionId, tabId);
    let occ = this.occurrences.get(key);
    if (!occ) {
      const controller = new AbortController();
      const navigation = createSnapshotStore({ address: '', params: undefined, revision: 0 });
      occ = {
        sessionId,
        tabId,
        signal: controller.signal,
        controller,
        navigation,
        pinRelease: null,
        pinnedAddress: null,
      };
      this.occurrences.set(key, occ);
    }
    return occ;
  }

  navigate(sessionId, tabId, { address, params }) {
    const occ = this.ensure(sessionId, tabId);
    if (occ.pinnedAddress !== address) {
      occ.pinRelease?.();
      occ.pinnedAddress = address;
      occ.pinRelease = isResourceAddress(address) && typeof this.pin === 'function'
        ? this.pin(address, occ.signal)
        : null;
    }
    const prev = occ.navigation.getSnapshot();
    occ.navigation.set({
      address,
      params,
      revision: prev.revision + 1,
    });
    return occ.navigation.getSnapshot();
  }

  occurrence(sessionId, tabId) {
    return this.occurrences.get(this._key(sessionId, tabId));
  }

  drop(sessionId, tabId) {
    const key = this._key(sessionId, tabId);
    const occ = this.occurrences.get(key);
    if (!occ) return;
    occ.pinRelease?.();
    occ.controller.abort();
    this.occurrences.delete(key);
  }

  dropSession(sessionId) {
    for (const [key, occ] of [...this.occurrences.entries()]) {
      if (occ.sessionId === sessionId) {
        occ.pinRelease?.();
        occ.controller.abort();
        this.occurrences.delete(key);
      }
    }
  }
}

/** Capture chat scrollTop, draft input value/selection, and active view so opening/closing resource pane never clobbers chat state. */
export function captureHostViewState(root) {
  if (!root || typeof root.querySelector !== 'function') return null;
  const scrollEl = root.querySelector('#scroll');
  const inputEl = root.querySelector('#input');
  return {
    scrollTop: typeof scrollEl?.scrollTop === 'number' ? scrollEl.scrollTop : 0,
    draftValue: typeof inputEl?.value === 'string' ? inputEl.value : '',
    selectionStart: typeof inputEl?.selectionStart === 'number' ? inputEl.selectionStart : null,
    selectionEnd: typeof inputEl?.selectionEnd === 'number' ? inputEl.selectionEnd : null,
    capturedAt: Date.now(),
  };
}

export function restoreHostViewState(root, state) {
  if (!root || !state || typeof root.querySelector !== 'function') return;
  const scrollEl = root.querySelector('#scroll');
  if (scrollEl && typeof state.scrollTop === 'number') {
    scrollEl.scrollTop = state.scrollTop;
  }
  const inputEl = root.querySelector('#input');
  if (inputEl && typeof state.draftValue === 'string' && inputEl.value === state.draftValue) {
    try {
      if (typeof state.selectionStart === 'number' && typeof state.selectionEnd === 'number') {
        inputEl.setSelectionRange?.(state.selectionStart, state.selectionEnd);
      }
    } catch {}
  }
}

export class SidebarRightController {
  constructor(tabs, { pin = null, onSurfaceChange = null } = {}) {
    this.tabs = tabs;
    this.tabDomain = new TabDomain(pin);
    this.onSurfaceChange = onSurfaceChange;
    this.mounted = createSnapshotStore(undefined);
    this.sessions = new Map();
    this.closeHandlers = new Map();
    this.seq = 0;
  }

  _mint = () => `dsh-${++this.seq}`;

  _ensureSurface(sessionId) {
    if (!sessionId || typeof sessionId !== 'string') {
      throw new Error('sidebarRight: sessionId required');
    }
    let surface = this.sessions.get(sessionId);
    if (!surface) {
      surface = {
        layout: createInitialState({ next: this._mint, expanded: false, mode: 'push' }),
        history: EMPTY_HISTORY,
        savedHostState: null,
      };
      this.sessions.set(sessionId, surface);
    }
    return surface;
  }

  mountSession(sessionId) {
    if (sessionId) this._ensureSurface(sessionId);
    this.mounted.set(sessionId || undefined);
    this._emitChange(sessionId);
  }

  surfaceOf(sessionId = this.mounted.getSnapshot()) {
    return sessionId ? this.sessions.get(sessionId) : undefined;
  }

  registerCloseHandler(kind, handler) {
    this.closeHandlers.set(kind, handler);
    return () => {
      if (this.closeHandlers.get(kind) === handler) this.closeHandlers.delete(kind);
    };
  }

  _commit(sessionId, surface, ops) {
    if (!ops.length) return surface;
    const stepped = record(surface.history, surface.layout, ops);
    surface.layout = stepped.state;
    surface.history = stepped.history;
    this._emitChange(sessionId);
    return surface;
  }

  _emitChange(sessionId) {
    if (typeof this.onSurfaceChange === 'function') {
      try {
        this.onSurfaceChange(sessionId, this.sessions.get(sessionId));
      } catch {}
    }
  }

  openResource(address, options = {}) {
    const sessionId = options.sessionId || this.mounted.getSnapshot();
    if (!sessionId) throw new Error('sidebarRight: no session mounted');
    if (!isResourceAddress(address)) {
      throw new Error(`sidebarRight: unsupported resource scheme "${address}"`);
    }
    const surface = this._ensureSurface(sessionId);
    const claim = this.tabs.claim(address, options.kind);
    const ops = [];
    if (options.destination !== 'float') {
      ops.push(...planSetExpanded(surface.layout, true));
    }
    const openOps = planOpenContent(surface.layout, this._mint, {
      kind: claim.kind,
      contentId: claim.contentId,
      title: claim.title,
      paneId: options.paneId,
      revealIfOpened: options.revealIfOpened !== false,
      replaceTab: options.replaceTab,
      destination: options.destination,
    });
    ops.push(...openOps);
    this._commit(sessionId, surface, ops);

    const settledTabId = options.destination === 'float'
      ? findHostContentTab(surface.layout, 'float', claim.contentId, claim.kind)
      : findContentTab(surface.layout, claim.contentId, claim.kind);
    const targetTabId = settledTabId || surface.layout.nodes[surface.layout.activePaneId]?.activeTabId;
    if (targetTabId) {
      this.tabDomain.navigate(sessionId, targetTabId, { address, params: options.params });
      this._emitChange(sessionId);
    }
    return targetTabId;
  }

  focus(tabId, sessionId = this.mounted.getSnapshot()) {
    if (!sessionId) return;
    const surface = this.sessions.get(sessionId);
    if (!surface || !surface.layout.tabs[tabId]) return;
    const ops = [...planSetExpanded(surface.layout, true), ...planFocusTab(surface.layout, tabId)];
    this._commit(sessionId, surface, ops);
  }

  close(tabId, sessionId = this.mounted.getSnapshot()) {
    if (!sessionId) return;
    const surface = this.sessions.get(sessionId);
    if (!surface) return;
    const tab = surface.layout.tabs[tabId];
    if (!tab) return;
    this.closeHandlers.get(tab.kind)?.(sessionId, tab);
    this.tabDomain.drop(sessionId, tabId);
    const ops = planCloseTab(surface.layout, tabId);
    const remainingTabs = Object.keys(surface.layout.tabs).length - 1;
    if (remainingTabs <= 0) {
      ops.push(...planSetExpanded(surface.layout, false));
    }
    this._commit(sessionId, surface, ops);
  }

  hideAll(sessionId = this.mounted.getSnapshot()) {
    if (!sessionId) return;
    const surface = this.sessions.get(sessionId);
    if (!surface) return;
    this._commit(sessionId, surface, planSetExpanded(surface.layout, false));
  }

  toggleExpanded(sessionId = this.mounted.getSnapshot()) {
    if (!sessionId) return;
    const surface = this._ensureSurface(sessionId);
    this._commit(sessionId, surface, planSetExpanded(surface.layout, !surface.layout.expanded));
  }

  setMode(mode, sessionId = this.mounted.getSnapshot()) {
    if (!sessionId) return;
    const surface = this._ensureSurface(sessionId);
    this._commit(sessionId, surface, planSetMode(surface.layout, mode));
  }

  split(paneId, sessionId = this.mounted.getSnapshot()) {
    if (!sessionId) return undefined;
    const surface = this.sessions.get(sessionId);
    if (!surface) return undefined;
    const ops = planSplitPane(surface.layout, this._mint, paneId);
    if (!ops.length) return undefined;
    this._commit(sessionId, surface, ops);
    return dockPaneIds(surface.layout).at(-1);
  }

  active(sessionId = this.mounted.getSnapshot()) {
    const surface = sessionId ? this.sessions.get(sessionId) : undefined;
    if (!surface) return undefined;
    const pane = getPane(surface.layout, surface.layout.activePaneId);
    return pane.activeTabId ? surface.layout.tabs[pane.activeTabId] : undefined;
  }

  tabsIn(sessionId = this.mounted.getSnapshot()) {
    const surface = sessionId ? this.sessions.get(sessionId) : undefined;
    return surface ? Object.values(surface.layout.tabs) : [];
  }

  isExpanded(sessionId = this.mounted.getSnapshot()) {
    return this.sessions.get(sessionId)?.layout.expanded ?? false;
  }

  dropSession(sessionId) {
    this.tabDomain.dropSession(sessionId);
    this.sessions.delete(sessionId);
    if (this.mounted.getSnapshot() === sessionId) {
      this.mounted.set(undefined);
    }
  }
}
