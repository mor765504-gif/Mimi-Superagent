// Ported from @deepseek-ai/dsh-client-ui-dockkit (MIT License, Copyright (c) 2026 DeepSeek)
// Pinned upstream commit: 841f76d3c51966375ebed9b25512ebce4ac02079
// Pure layout state machine (no React, no DOM).

export const EMPTY_HISTORY = Object.freeze({ past: [], future: [] });

export function createInitialState({ next = () => `id-${Math.random().toString(36).slice(2, 8)}`, expanded = false, mode = 'push' } = {}) {
  const rootPaneId = next();
  return {
    root: rootPaneId,
    activePaneId: rootPaneId,
    expanded,
    mode,
    floats: [],
    nodes: {
      [rootPaneId]: { kind: 'pane', id: rootPaneId, host: 'dock', tabs: [], activeTabId: undefined, rect: undefined },
    },
    tabs: {},
  };
}

export function getPane(state, paneId) {
  const node = state.nodes[paneId];
  if (!node || node.kind !== 'pane') throw new Error(`layout: missing pane ${paneId}`);
  return node;
}

export function dockPaneIds(state) {
  const out = [];
  const visit = (nodeId) => {
    const node = state.nodes[nodeId];
    if (!node) return;
    if (node.kind === 'pane') {
      if (node.host === 'dock') out.push(node.id);
      return;
    }
    for (const child of node.children) visit(child);
  };
  visit(state.root);
  return out;
}

export function activeDockPaneId(state) {
  const active = state.nodes[state.activePaneId];
  if (active?.kind === 'pane' && active.host === 'dock') return active.id;
  return dockPaneIds(state)[0];
}

export function findTabPane(state, tabId) {
  for (const node of Object.values(state.nodes)) {
    if (node.kind === 'pane' && node.tabs.includes(tabId)) return node;
  }
  throw new Error(`layout: tab ${tabId} has no pane`);
}

export function findContentTab(state, contentId, kind) {
  for (const tab of Object.values(state.tabs)) {
    if (tab.contentId === contentId && (!kind || tab.kind === kind)) return tab.id;
  }
  return undefined;
}

export function findPaneContentTab(state, paneId, contentId, kind) {
  const pane = getPane(state, paneId);
  return pane.tabs.find((id) => {
    const tab = state.tabs[id];
    return tab && tab.contentId === contentId && (!kind || tab.kind === kind);
  });
}

export function findHostContentTab(state, host, contentId, kind) {
  for (const node of Object.values(state.nodes)) {
    if (node.kind !== 'pane' || node.host !== host) continue;
    const hit = node.tabs.find((id) => {
      const tab = state.tabs[id];
      return tab && tab.contentId === contentId && (!kind || tab.kind === kind);
    });
    if (hit) return hit;
  }
  return undefined;
}

export function canSplit(state) {
  return dockPaneIds(state).length < 2;
}

function findParent(state, targetId) {
  for (const node of Object.values(state.nodes)) {
    if (node.kind === 'split' && node.children.includes(targetId)) return node;
  }
  return undefined;
}

function replaceInParent(state, targetId, replacementId) {
  if (state.root === targetId) return { ...state, root: replacementId };
  const parent = findParent(state, targetId);
  if (!parent) return state;
  const children = parent.children.map((id) => (id === targetId ? replacementId : id));
  return { ...state, nodes: { ...state.nodes, [parent.id]: { ...parent, children } } };
}

export function applyOp(state, op) {
  switch (op.type) {
    case 'setExpanded': {
      if (state.expanded === op.expanded) return { state, inverse: [] };
      return {
        state: { ...state, expanded: op.expanded },
        inverse: [{ type: 'setExpanded', expanded: state.expanded }],
      };
    }
    case 'setMode': {
      if (state.mode === op.mode) return { state, inverse: [] };
      return {
        state: { ...state, mode: op.mode },
        inverse: [{ type: 'setMode', mode: state.mode }],
      };
    }
    case 'focusTab': {
      const pane = findTabPane(state, op.tabId);
      const prevPaneId = state.activePaneId;
      const prevTabId = pane.activeTabId;
      const floats = pane.host === 'float' ? [...state.floats.filter((id) => id !== pane.id), pane.id] : state.floats;
      return {
        state: {
          ...state,
          activePaneId: pane.id,
          floats,
          nodes: { ...state.nodes, [pane.id]: { ...pane, activeTabId: op.tabId } },
        },
        inverse: [{ type: 'restoreFocus', activePaneId: prevPaneId, floats: state.floats, paneActiveTabs: { [pane.id]: prevTabId } }],
      };
    }
    case 'restoreFocus': {
      const nodes = { ...state.nodes };
      for (const [paneId, activeTabId] of Object.entries(op.paneActiveTabs || {})) {
        if (nodes[paneId]?.kind === 'pane') nodes[paneId] = { ...nodes[paneId], activeTabId };
      }
      return {
        state: { ...state, activePaneId: op.activePaneId ?? state.activePaneId, floats: op.floats ?? state.floats, nodes },
        inverse: [],
      };
    }
    case 'openTab': {
      const pane = getPane(state, op.paneId);
      const at = op.index ?? pane.tabs.length;
      const tabs = [...pane.tabs.slice(0, at), op.tab.id, ...pane.tabs.slice(at)];
      const floats = pane.host === 'float' ? [...state.floats.filter((id) => id !== pane.id), pane.id] : state.floats;
      return {
        state: {
          ...state,
          activePaneId: pane.id,
          floats,
          tabs: { ...state.tabs, [op.tab.id]: op.tab },
          nodes: { ...state.nodes, [pane.id]: { ...pane, tabs, activeTabId: op.tab.id } },
        },
        inverse: [{ type: 'closeTab', tabId: op.tab.id }],
      };
    }
    case 'closeTab': {
      const tab = state.tabs[op.tabId];
      if (!tab) return { state, inverse: [] };
      const pane = findTabPane(state, op.tabId);
      const index = pane.tabs.indexOf(op.tabId);
      const nextTabs = pane.tabs.filter((id) => id !== op.tabId);
      const nextActive = pane.activeTabId === op.tabId ? (nextTabs[Math.min(index, nextTabs.length - 1)] ?? undefined) : pane.activeTabId;
      const tabs = { ...state.tabs };
      delete tabs[op.tabId];
      const nextState = {
        ...state,
        tabs,
        nodes: { ...state.nodes, [pane.id]: { ...pane, tabs: nextTabs, activeTabId: nextActive } },
      };
      return {
        state: nextState,
        inverse: [{ type: 'openTab', paneId: pane.id, tab, index }],
      };
    }
    case 'split': {
      const pane = getPane(state, op.paneId);
      if (pane.host !== 'dock') throw new Error('layout: split requires docked pane');
      const newPane = { kind: 'pane', id: op.newPaneId, host: 'dock', tabs: [], activeTabId: undefined, rect: undefined };
      const parent = findParent(state, op.paneId);
      if (parent && parent.axis === op.axis) {
        const index = parent.children.indexOf(op.paneId);
        const at = op.direction === 'after' ? index + 1 : index;
        const children = [...parent.children.slice(0, at), op.newPaneId, ...parent.children.slice(at)];
        const sizes = parent.sizes.flatMap((s, i) => (i === index ? [s / 2, s / 2] : [s]));
        return {
          state: { ...state, nodes: { ...state.nodes, [op.newPaneId]: newPane, [parent.id]: { ...parent, children, sizes } } },
          inverse: [{ type: 'merge', paneId: op.newPaneId }],
        };
      }
      const rehomed = replaceInParent(state, op.paneId, op.newSplitId);
      const children = op.direction === 'after' ? [op.paneId, op.newPaneId] : [op.newPaneId, op.paneId];
      return {
        state: {
          ...rehomed,
          nodes: {
            ...rehomed.nodes,
            [op.newPaneId]: newPane,
            [op.newSplitId]: { kind: 'split', id: op.newSplitId, axis: op.axis, children, sizes: [0.5, 0.5] },
          },
        },
        inverse: [{ type: 'merge', paneId: op.newPaneId }],
      };
    }
    case 'merge': {
      const pane = getPane(state, op.paneId);
      if (pane.tabs.length > 0) throw new Error('layout: merge requires empty pane');
      if (pane.host === 'float') {
        const nodes = { ...state.nodes };
        delete nodes[op.paneId];
        const floats = state.floats.filter((id) => id !== op.paneId);
        const activePaneId = state.activePaneId === op.paneId ? dockPaneIds(state)[0] : state.activePaneId;
        return { state: { ...state, nodes, floats, activePaneId }, inverse: [] };
      }
      const parent = findParent(state, op.paneId);
      if (!parent) return { state, inverse: [] };
      const surviving = parent.children.filter((id) => id !== op.paneId);
      const nodes = { ...state.nodes };
      delete nodes[op.paneId];
      if (surviving.length === 1) {
        const survivorId = surviving[0];
        const rehomed = replaceInParent({ ...state, nodes }, parent.id, survivorId);
        const nextNodes = { ...rehomed.nodes };
        delete nextNodes[parent.id];
        return {
          state: {
            ...rehomed,
            nodes: nextNodes,
            activePaneId: state.activePaneId === op.paneId ? dockPaneIds({ ...rehomed, nodes: nextNodes })[0] : state.activePaneId,
          },
          inverse: [],
        };
      }
      const idx = parent.children.indexOf(op.paneId);
      const sizes = parent.sizes.filter((_, i) => i !== idx);
      const total = sizes.reduce((a, b) => a + b, 0) || 1;
      nodes[parent.id] = { ...parent, children: surviving, sizes: sizes.map((s) => s / total) };
      return { state: { ...state, nodes }, inverse: [] };
    }
    case 'openFloat': {
      const newPane = { kind: 'pane', id: op.paneId, host: 'float', tabs: [], activeTabId: undefined, rect: op.rect || { x: 40, y: 40, width: 420, height: 520 } };
      return {
        state: {
          ...state,
          activePaneId: op.paneId,
          floats: [...state.floats, op.paneId],
          nodes: { ...state.nodes, [op.paneId]: newPane },
        },
        inverse: [{ type: 'merge', paneId: op.paneId }],
      };
    }
    default:
      return { state, inverse: [] };
  }
}

export function replay(state, ops) {
  let current = state;
  for (const op of ops) current = applyOp(current, op).state;
  return current;
}

export function record(history, before, ops) {
  if (!ops.length) return { state: before, history };
  let current = before;
  const inverses = [];
  for (const op of ops) {
    const res = applyOp(current, op);
    current = res.state;
    inverses.unshift(...res.inverse);
  }
  return {
    state: current,
    history: {
      past: [...history.past.slice(-49), { forward: ops, backward: inverses }],
      future: [],
    },
  };
}

export function planSetExpanded(state, expanded) {
  return state.expanded === expanded ? [] : [{ type: 'setExpanded', expanded }];
}

export function planSetMode(state, mode) {
  return state.mode === mode ? [] : [{ type: 'setMode', mode }];
}

export function planFocusTab(state, tabId) {
  if (!state.tabs[tabId]) return [];
  return [{ type: 'focusTab', tabId }];
}

export function planOpenContent(state, mint, { kind, contentId, title, paneId, revealIfOpened = true, replaceTab, destination }) {
  if (destination === 'float') {
    const existingFloat = findHostContentTab(state, 'float', contentId, kind);
    if (existingFloat && revealIfOpened) return [{ type: 'focusTab', tabId: existingFloat }];
    const floatPaneId = mint();
    const tabId = mint();
    return [
      { type: 'openFloat', paneId: floatPaneId, rect: { x: 48, y: 56, width: 440, height: 540 } },
      { type: 'openTab', paneId: floatPaneId, tab: { id: tabId, kind, contentId, title } },
    ];
  }
  if (revealIfOpened) {
    const existing = findContentTab(state, contentId, kind);
    if (existing) return [{ type: 'focusTab', tabId: existing }];
  }
  const targetPaneId = paneId ?? activeDockPaneId(state);
  const tabId = mint();
  const ops = [];
  if (replaceTab && state.tabs[replaceTab]) {
    const replacedPane = findTabPane(state, replaceTab);
    const idx = replacedPane.tabs.indexOf(replaceTab);
    ops.push({ type: 'closeTab', tabId: replaceTab });
    ops.push({ type: 'openTab', paneId: replacedPane.id, tab: { id: tabId, kind, contentId, title }, index: idx });
  } else {
    ops.push({ type: 'openTab', paneId: targetPaneId, tab: { id: tabId, kind, contentId, title } });
  }
  return ops;
}

export function planCloseTab(state, tabId) {
  if (!state.tabs[tabId]) return [];
  const pane = findTabPane(state, tabId);
  const ops = [{ type: 'closeTab', tabId }];
  if (pane.tabs.length === 1 && (pane.host === 'float' || dockPaneIds(state).length > 1)) {
    ops.push({ type: 'merge', paneId: pane.id });
  }
  return ops;
}

export function planSplitPane(state, mint, paneId, makeTab) {
  if (!canSplit(state)) return [];
  const target = paneId ?? activeDockPaneId(state);
  const newPaneId = mint();
  const newSplitId = mint();
  const ops = [{ type: 'split', paneId: target, axis: 'horizontal', direction: 'after', newPaneId, newSplitId }];
  if (typeof makeTab === 'function') {
    const seed = makeTab(newPaneId);
    if (seed) ops.push({ type: 'openTab', paneId: newPaneId, tab: seed });
  }
  return ops;
}
