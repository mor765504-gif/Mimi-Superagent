// VNext17 Seam-2 (P1): Append-only conversation message tree with branch isolation.
// Preserves full message history across edit, regenerate, and branch operations
// using (parent_message_id, branch_id, edited_from_id) and fences run_id receipts
// so stale runs from another branch can never project into the active branch.

export const DEFAULT_BRANCH_ID = 'main';
export const TREE_META_KEY = 'ui26_message_tree_v1';

const ROOT_KEY = '__ROOT__';

export function normalizeTreeId(value) {
  if (typeof value === 'string') {
    const trimmed = value.trim();
    return trimmed ? trimmed : null;
  }
  if (typeof value === 'number' && Number.isSafeInteger(value)) {
    return String(value);
  }
  return null;
}

export function extractTreeMeta(message) {
  if (!message || typeof message !== 'object') {
    return { parent_message_id: undefined, branch_id: null, edited_from_id: null, regenerated_from_id: null };
  }
  let meta = message.display_metadata;
  if (typeof meta === 'string') {
    try { meta = JSON.parse(meta); } catch { meta = null; }
  }
  const treeMeta = (meta && typeof meta === 'object' && meta[TREE_META_KEY] && typeof meta[TREE_META_KEY] === 'object')
    ? meta[TREE_META_KEY]
    : (message.message_tree_identity && typeof message.message_tree_identity === 'object'
      ? message.message_tree_identity
      : null);

  const hasExplicitParent = Object.hasOwn(message, 'parent_message_id')
    || (treeMeta != null && Object.hasOwn(treeMeta, 'parent_message_id'));
  const rawParent = Object.hasOwn(message, 'parent_message_id')
    ? message.parent_message_id
    : treeMeta?.parent_message_id;

  return {
    parent_message_id: hasExplicitParent ? normalizeTreeId(rawParent) : undefined,
    branch_id: normalizeTreeId(message.branch_id ?? treeMeta?.branch_id),
    edited_from_id: normalizeTreeId(message.edited_from_id ?? treeMeta?.edited_from_id),
    regenerated_from_id: normalizeTreeId(message.regenerated_from_id ?? treeMeta?.regenerated_from_id),
  };
}

export class MessageTree {
  constructor({ sessionId = '', defaultBranchId = DEFAULT_BRANCH_ID } = {}) {
    this.sessionId = String(sessionId || '');
    this.defaultBranchId = normalizeTreeId(defaultBranchId) || DEFAULT_BRANCH_ID;
    this.activeBranchId = this.defaultBranchId;
    this.nodes = new Map(); // node_id -> message record
    this.aliases = new Map(); // external id/presentation_key -> node_id
    this.childrenByParent = new Map(); // parent_node_id | ROOT_KEY -> [node_id, ...]
    this.selectedChildByParent = new Map(); // parent_node_id | ROOT_KEY -> node_id
    this.branches = new Map(); // branch_id -> branch descriptor
    this.runToBranch = new Map(); // run_id -> branch_id
    this._branchCounter = 0;
    this._nodeCounter = 0;

    this._ensureBranch(this.defaultBranchId, {
      parent_message_id: null,
      edited_from_id: null,
      regenerated_from_id: null,
      tip_node_id: null,
    });
  }

  _nextBranchId(prefix = 'branch') {
    this._branchCounter += 1;
    let candidate = `${prefix}-${this._branchCounter}`;
    while (this.branches.has(candidate)) {
      this._branchCounter += 1;
      candidate = `${prefix}-${this._branchCounter}`;
    }
    return candidate;
  }

  _ensureBranch(branchId, initial = {}) {
    const bid = normalizeTreeId(branchId) || this.defaultBranchId;
    let branch = this.branches.get(bid);
    if (!branch) {
      branch = {
        branch_id: bid,
        parent_message_id: normalizeTreeId(initial.parent_message_id),
        edited_from_id: normalizeTreeId(initial.edited_from_id),
        regenerated_from_id: normalizeTreeId(initial.regenerated_from_id),
        tip_node_id: normalizeTreeId(initial.tip_node_id),
        run_ids: new Set(),
      };
      this.branches.set(bid, branch);
    }
    return branch;
  }

  _parentKey(parentId) {
    return parentId ? String(parentId) : ROOT_KEY;
  }

  _indexAliases(nodeId, msg) {
    this.aliases.set(nodeId, nodeId);
    for (const candidate of [msg.message_id, msg.native_message_id, msg.presentation_key, msg.local_key]) {
      const norm = normalizeTreeId(candidate);
      if (norm) this.aliases.set(norm, nodeId);
    }
  }

  _registerChild(parentNodeId, nodeId) {
    const key = this._parentKey(parentNodeId);
    let list = this.childrenByParent.get(key);
    if (!list) {
      list = [];
      this.childrenByParent.set(key, list);
    }
    if (!list.includes(nodeId)) {
      list.push(nodeId);
    }
  }

  _selectPathTo(nodeId) {
    const visited = new Set();
    let curId = nodeId ? this.resolveNodeId(nodeId) : null;
    while (curId && !visited.has(curId)) {
      visited.add(curId);
      const node = this.nodes.get(curId);
      if (!node) break;
      const parentNodeId = node.parent_message_id ? this.resolveNodeId(node.parent_message_id) : null;
      this.selectedChildByParent.set(this._parentKey(parentNodeId), curId);
      curId = parentNodeId;
    }
  }

  resolveNodeId(id) {
    const norm = normalizeTreeId(id);
    if (!norm) return null;
    if (this.nodes.has(norm)) return norm;
    const mapped = this.aliases.get(norm);
    return mapped && this.nodes.has(mapped) ? mapped : null;
  }

  getNode(id) {
    const nodeId = this.resolveNodeId(id);
    return nodeId ? this.nodes.get(nodeId) : null;
  }

  canonicalIdOf(idOrNode) {
    if (!idOrNode) return null;
    const node = typeof idOrNode === 'object' ? idOrNode : this.getNode(idOrNode);
    if (!node) return normalizeTreeId(idOrNode);
    return normalizeTreeId(node.message_id ?? node.node_id ?? node.presentation_key);
  }

  branchForRun(runId) {
    const rid = normalizeTreeId(runId);
    return rid ? (this.runToBranch.get(rid) || null) : null;
  }

  bindRunToBranch(runId, branchId = this.activeBranchId) {
    const rid = normalizeTreeId(runId);
    const bid = normalizeTreeId(branchId) || this.activeBranchId;
    if (!rid) return { ok: true, branch_id: bid, conflict: false };
    const existing = this.runToBranch.get(rid);
    if (existing && existing !== bid) {
      return { ok: false, branch_id: existing, conflict: true };
    }
    this.runToBranch.set(rid, bid);
    const branch = this._ensureBranch(bid);
    branch.run_ids.add(rid);
    return { ok: true, branch_id: bid, conflict: false };
  }

  canProjectRun(runId, targetBranchId = this.activeBranchId) {
    const rid = normalizeTreeId(runId);
    if (!rid) return true;
    const bound = this.runToBranch.get(rid);
    if (!bound) return true;
    const target = normalizeTreeId(targetBranchId) || this.activeBranchId;
    return bound === target;
  }

  /**
   * Insert a new message node or update an existing streaming node in place
   * (e.g. delta accumulation or verified native_message_id upgrade) without
   * ever overwriting a distinct historical message.
   */
  upsertMessage(message, { branchId, parentMessageId, editedFromId, regeneratedFromId, select = false } = {}) {
    if (!message || typeof message !== 'object') return null;

    const extracted = extractTreeMeta(message);
    const existingId = this.resolveNodeId(message.node_id)
      || this.resolveNodeId(message.presentation_key)
      || this.resolveNodeId(message.message_id)
      || this.resolveNodeId(message.local_key);

    if (existingId) {
      const existing = this.nodes.get(existingId);
      // Never silently overwrite a verified node with a different verified message_id.
      const incomingMid = normalizeTreeId(message.message_id);
      if (existing.native_identity === 'verified' && incomingMid && existing.message_id && existing.message_id !== incomingMid) {
        return existing;
      }
      const preservedParent = existing.parent_message_id ?? null;
      const preservedBranch = existing.branch_id || this.defaultBranchId;
      const preservedEditedFrom = existing.edited_from_id ?? null;
      const preservedRegenFrom = existing.regenerated_from_id ?? null;
      const prevCanonical = this.canonicalIdOf(existing);
      Object.assign(existing, message, {
        node_id: existingId,
        parent_message_id: preservedParent,
        branch_id: preservedBranch,
        edited_from_id: preservedEditedFrom,
        ...(preservedRegenFrom ? { regenerated_from_id: preservedRegenFrom } : {}),
      });
      this._indexAliases(existingId, existing);
      const nextCanonical = this.canonicalIdOf(existing);
      if (nextCanonical && (nextCanonical !== prevCanonical || nextCanonical !== existingId)) {
        const children = this.childrenByParent.get(this._parentKey(existingId)) || [];
        for (const childId of children) {
          const child = this.nodes.get(childId);
          if (child && (child.parent_message_id === prevCanonical || child.parent_message_id === existingId)) {
            child.parent_message_id = nextCanonical;
          }
        }
        for (const branch of this.branches.values()) {
          if (branch.parent_message_id === prevCanonical || branch.parent_message_id === existingId) {
            branch.parent_message_id = nextCanonical;
          }
          if (branch.edited_from_id === prevCanonical || branch.edited_from_id === existingId) {
            branch.edited_from_id = nextCanonical;
          }
        }
      }
      if (existing.run_id) this.bindRunToBranch(existing.run_id, preservedBranch);
      if (select || preservedBranch === this.activeBranchId) {
        this._selectPathTo(existingId);
      }
      return existing;
    }

    const runBoundBranch = message.run_id ? this.branchForRun(message.run_id) : null;
    const resolvedBranchId = normalizeTreeId(branchId)
      || extracted.branch_id
      || runBoundBranch
      || this.activeBranchId;
    const branch = this._ensureBranch(resolvedBranchId);

    const rawParent = parentMessageId !== undefined
      ? normalizeTreeId(parentMessageId)
      : (extracted.parent_message_id !== undefined
        ? extracted.parent_message_id
        : (branch.tip_node_id ? this.canonicalIdOf(branch.tip_node_id) : branch.parent_message_id));

    const parentNode = rawParent ? this.getNode(rawParent) : null;
    const parentNodeId = parentNode ? parentNode.node_id : null;
    const canonicalParentId = parentNode ? this.canonicalIdOf(parentNode) : rawParent;

    const resolvedEditedFrom = normalizeTreeId(editedFromId) ?? extracted.edited_from_id ?? null;
    const resolvedRegenFrom = normalizeTreeId(regeneratedFromId) ?? extracted.regenerated_from_id ?? null;

    const nodeId = normalizeTreeId(message.node_id)
      || normalizeTreeId(message.presentation_key)
      || normalizeTreeId(message.message_id)
      || normalizeTreeId(message.local_key)
      || `node:${resolvedBranchId}:${++this._nodeCounter}`;

    const stored = Object.assign(message, {
      node_id: nodeId,
      parent_message_id: canonicalParentId ?? null,
      branch_id: resolvedBranchId,
      edited_from_id: resolvedEditedFrom,
      ...(resolvedRegenFrom ? { regenerated_from_id: resolvedRegenFrom } : {}),
    });

    this.nodes.set(nodeId, stored);
    this._indexAliases(nodeId, stored);
    this._registerChild(parentNodeId, nodeId);

    // Advance branch tip only if this message extends the branch's current tip or starts it.
    if (!branch.tip_node_id || parentNodeId === branch.tip_node_id || (branch.tip_node_id && this.resolveNodeId(branch.tip_node_id) === parentNodeId)) {
      branch.tip_node_id = nodeId;
    } else if (!this.getNode(branch.tip_node_id)) {
      branch.tip_node_id = nodeId;
    } else if (stored.branch_id === resolvedBranchId) {
      branch.tip_node_id = nodeId;
    }

    if (stored.run_id) {
      this.bindRunToBranch(stored.run_id, resolvedBranchId);
    }
    if (select || resolvedBranchId === this.activeBranchId) {
      this._selectPathTo(nodeId);
    }
    return stored;
  }

  /**
   * Create a new branch by editing an existing message (typically role='user').
   * The original message and all its descendants remain completely immutable.
   */
  editMessage(targetId, newContent, { branchId, runId = null, messageId = null, presentationKey = null, extra = {} } = {}) {
    const target = this.getNode(targetId);
    if (!target) {
      throw Object.assign(new Error(`Message not found for edit: ${targetId}`), { code: 'MESSAGE_NOT_FOUND' });
    }
    const nextBranchId = normalizeTreeId(branchId) || this._nextBranchId('edit');
    const editedFromId = this.canonicalIdOf(target);
    const parentMessageId = target.parent_message_id ?? null;
    const parentNodeId = parentMessageId ? this.resolveNodeId(parentMessageId) : null;

    this._ensureBranch(nextBranchId, {
      parent_message_id: parentMessageId,
      edited_from_id: editedFromId,
      regenerated_from_id: null,
      tip_node_id: parentNodeId,
    });

    const pKey = normalizeTreeId(presentationKey) || `${nextBranchId}:edit:${target.node_id}`;
    const nextNode = this.upsertMessage({
      ...extra,
      role: target.role,
      content: String(newContent ?? ''),
      message_id: messageId != null ? String(messageId) : null,
      native_message_id: messageId != null ? String(messageId) : null,
      native_identity: messageId != null ? 'verified' : 'pending',
      stream_message_id: null,
      presentation_key: pKey,
      local_key: pKey,
      session_id: target.session_id || this.sessionId,
      origin_session_id: target.origin_session_id || target.session_id || this.sessionId,
      run_id: runId || null,
      status: runId ? 'running' : 'pending',
    }, {
      branchId: nextBranchId,
      parentMessageId,
      editedFromId,
      select: true,
    });

    this.activeBranchId = nextBranchId;
    if (runId) this.bindRunToBranch(runId, nextBranchId);

    return {
      branch_id: nextBranchId,
      parent_message_id: parentMessageId,
      edited_from_id: editedFromId,
      node: nextNode,
      original_node: target,
    };
  }

  /**
   * Create a new branch to regenerate an assistant response (or re-run from a user prompt)
   * without overwriting the previous assistant message or its descendants.
   */
  regenerateFrom(targetId, { branchId, runId = null } = {}) {
    const target = this.getNode(targetId);
    if (!target) {
      throw Object.assign(new Error(`Message not found for regenerate: ${targetId}`), { code: 'MESSAGE_NOT_FOUND' });
    }
    const isAssistant = target.role === 'assistant';
    const anchorParentId = isAssistant ? (target.parent_message_id ?? null) : this.canonicalIdOf(target);
    const anchorNodeId = anchorParentId ? this.resolveNodeId(anchorParentId) : null;
    const regeneratedFromId = isAssistant ? this.canonicalIdOf(target) : null;
    const nextBranchId = normalizeTreeId(branchId) || this._nextBranchId('regen');

    this._ensureBranch(nextBranchId, {
      parent_message_id: anchorParentId,
      edited_from_id: null,
      regenerated_from_id: regeneratedFromId,
      tip_node_id: anchorNodeId,
    });

    this.activeBranchId = nextBranchId;
    if (anchorNodeId) this._selectPathTo(anchorNodeId);
    if (runId) this.bindRunToBranch(runId, nextBranchId);

    return {
      branch_id: nextBranchId,
      parent_message_id: anchorParentId,
      edited_from_id: null,
      regenerated_from_id: regeneratedFromId,
      original_node: target,
    };
  }

  /**
   * Create a new branch rooted at any historical message without mutating
   * existing children of that message.
   */
  branchFrom(anchorId, { branchId, runId = null } = {}) {
    const anchor = this.getNode(anchorId);
    if (!anchor) {
      throw Object.assign(new Error(`Message not found for branch: ${anchorId}`), { code: 'MESSAGE_NOT_FOUND' });
    }
    const anchorCanonical = this.canonicalIdOf(anchor);
    const nextBranchId = normalizeTreeId(branchId) || this._nextBranchId('branch');

    this._ensureBranch(nextBranchId, {
      parent_message_id: anchorCanonical,
      edited_from_id: null,
      regenerated_from_id: null,
      tip_node_id: anchor.node_id,
    });

    this.activeBranchId = nextBranchId;
    this._selectPathTo(anchor.node_id);
    if (runId) this.bindRunToBranch(runId, nextBranchId);

    return {
      branch_id: nextBranchId,
      parent_message_id: anchorCanonical,
      edited_from_id: null,
      anchor_node: anchor,
    };
  }

  selectBranch(branchId) {
    const bid = normalizeTreeId(branchId);
    if (!bid || !this.branches.has(bid)) return false;
    this.activeBranchId = bid;
    const branch = this.branches.get(bid);
    if (branch.tip_node_id) {
      this._selectPathTo(branch.tip_node_id);
    }
    return true;
  }

  getBranchMessages(branchId = this.activeBranchId) {
    const bid = normalizeTreeId(branchId) || this.activeBranchId;
    const branch = this.branches.get(bid);
    if (!branch || !branch.tip_node_id) return [];
    const path = [];
    const visited = new Set();
    let curId = this.resolveNodeId(branch.tip_node_id);
    while (curId && !visited.has(curId)) {
      visited.add(curId);
      const node = this.nodes.get(curId);
      if (!node) break;
      path.push(node);
      curId = node.parent_message_id ? this.resolveNodeId(node.parent_message_id) : null;
    }
    path.reverse();
    return path;
  }

  getActivePath() {
    return this.getBranchMessages(this.activeBranchId);
  }

  getSiblings(nodeId) {
    const node = this.getNode(nodeId);
    if (!node) return { siblings: [], index: -1, count: 0, parent_message_id: null };
    const parentNodeId = node.parent_message_id ? this.resolveNodeId(node.parent_message_id) : null;
    const list = (this.childrenByParent.get(this._parentKey(parentNodeId)) || [])
      .map(id => this.nodes.get(id))
      .filter(Boolean);
    const index = list.findIndex(n => n.node_id === node.node_id);
    return {
      siblings: list,
      index,
      count: list.length,
      parent_message_id: node.parent_message_id ?? null,
    };
  }

  listBranches() {
    return [...this.branches.values()].map(b => ({
      branch_id: b.branch_id,
      parent_message_id: b.parent_message_id,
      edited_from_id: b.edited_from_id,
      regenerated_from_id: b.regenerated_from_id,
      tip_node_id: b.tip_node_id,
      run_ids: [...b.run_ids],
      active: b.branch_id === this.activeBranchId,
    }));
  }

  allMessages() {
    return [...this.nodes.values()];
  }
}

export function createMessageTree(options = {}) {
  return new MessageTree(options);
}
