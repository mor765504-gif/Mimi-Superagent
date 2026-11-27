import test from 'node:test';
import assert from 'node:assert/strict';
import { ChatSession } from '../../../web/shared/chat/session.js';
import { DEFAULT_BRANCH_ID, MessageTree, TREE_META_KEY } from '../../../web/shared/chat/message-tree.js';

function completeTurn(session, { runId, userText, assistantText, userMsgId, assistantMsgId }) {
  session.apply({
    name: 'run.started',
    payload: {
      session_id: session.session_id,
      origin_session_id: session.origin_session_id,
      run_id: runId,
      seq: 1,
      user_message: { role: 'user', content: userText },
    },
  });
  session.apply({
    name: 'assistant.delta',
    payload: {
      session_id: session.session_id,
      origin_session_id: session.origin_session_id,
      run_id: runId,
      message_id: `${runId}:wire`,
      delta: assistantText,
      seq: 2,
    },
  });
  session.apply({
    name: 'assistant.completed',
    payload: {
      session_id: session.session_id,
      origin_session_id: session.origin_session_id,
      run_id: runId,
      message_id: `${runId}:wire`,
      content: assistantText,
      seq: 3,
      ...(assistantMsgId ? {
        native_message_identity: {
          origin_session_id: session.origin_session_id,
          session_id: session.session_id,
          run_id: runId,
          stream_message_id: `${runId}:wire`,
          message_id: assistantMsgId,
          native_identity: 'verified',
          role: 'assistant',
        },
      } : {}),
      ...(userMsgId ? {
        native_user_message_identity: {
          origin_session_id: session.origin_session_id,
          session_id: session.session_id,
          run_id: runId,
          stream_message_id: `${runId}:wire`,
          message_id: userMsgId,
          native_identity: 'verified',
          role: 'user',
        },
      } : {}),
    },
  });
  session.apply({
    name: 'run.completed',
    payload: {
      session_id: session.session_id,
      origin_session_id: session.origin_session_id,
      run_id: runId,
      message_id: `${runId}:wire`,
      seq: 4,
    },
  });
}

test('W03-P1-1: editMessage creates sibling branch with parent_message_id & edited_from_id without overwriting old history', () => {
  const session = new ChatSession('s-tree');
  completeTurn(session, { runId: 'r1', userText: 'Turn 1 prompt', assistantText: 'Turn 1 answer', userMsgId: 101, assistantMsgId: 102 });
  completeTurn(session, { runId: 'r2', userText: 'Turn 2 original', assistantText: 'Turn 2 original answer', userMsgId: 201, assistantMsgId: 202 });

  assert.equal(session.active_branch_id, DEFAULT_BRANCH_ID);
  assert.equal(session.messages.length, 4);
  assert.equal(session.messages[0].parent_message_id, null);
  assert.equal(session.messages[1].parent_message_id, '101');
  assert.equal(session.messages[2].parent_message_id, '102');
  assert.equal(session.messages[3].parent_message_id, '201');

  // Edit Turn 2 user message (id=201)
  const edited = session.editMessage('201', 'Turn 2 edited prompt', { runId: 'r2-edit' });
  assert.notEqual(edited.branch_id, DEFAULT_BRANCH_ID);
  assert.equal(edited.parent_message_id, '102');
  assert.equal(edited.edited_from_id, '201');
  assert.equal(edited.node.branch_id, edited.branch_id);
  assert.equal(edited.node.content, 'Turn 2 edited prompt');

  // Active branch now shows [U1, A1, U2_edited] (NOT old A2!)
  assert.deepEqual(session.messages.map(m => m.content), ['Turn 1 prompt', 'Turn 1 answer', 'Turn 2 edited prompt']);

  // New run completes on the edited branch
  session.apply({
    name: 'assistant.delta',
    payload: { session_id: 's-tree', origin_session_id: 's-tree', run_id: 'r2-edit', message_id: 'm2e', delta: 'Turn 2 edited answer', seq: 1 },
  });
  session.apply({
    name: 'run.completed',
    payload: { session_id: 's-tree', origin_session_id: 's-tree', run_id: 'r2-edit', message_id: 'm2e', seq: 2 },
  });
  assert.deepEqual(
    session.messages.map(m => m.content),
    ['Turn 1 prompt', 'Turn 1 answer', 'Turn 2 edited prompt', 'Turn 2 edited answer'],
  );

  // Sibling navigation sees both original U2 (201) and edited U2
  const siblings = session.tree.getSiblings(edited.node.node_id);
  assert.equal(siblings.count, 2);
  assert.equal(siblings.index, 1);
  assert.equal(siblings.siblings[0].content, 'Turn 2 original');
  assert.equal(siblings.siblings[1].content, 'Turn 2 edited prompt');

  // Switching back to main preserves original unmodified history with original presentation_keys
  assert.equal(session.selectBranch(DEFAULT_BRANCH_ID), true);
  assert.deepEqual(
    session.messages.map(m => m.content),
    ['Turn 1 prompt', 'Turn 1 answer', 'Turn 2 original', 'Turn 2 original answer'],
  );
  assert.equal(session.messages[2].message_id, '201');
  assert.equal(session.messages[3].message_id, '202');
});

test('W03-P1-2: regenerateFrom and branchFrom fence stale run receipts from projecting into the new branch', () => {
  const session = new ChatSession('s-fence');
  // Start Turn 1, still running (not terminal yet!)
  session.apply({
    name: 'run.started',
    payload: { session_id: 's-fence', origin_session_id: 's-fence', run_id: 'run-old', seq: 1, user_message: { role: 'user', content: 'Draft prompt' } },
  });
  session.apply({
    name: 'assistant.delta',
    payload: { session_id: 's-fence', origin_session_id: 's-fence', run_id: 'run-old', message_id: 'old-wire', delta: 'Old branch partial', seq: 2 },
  });
  const oldAssistantKey = session.messages[1].presentation_key;

  // User regenerates from the assistant message while old run is still in-flight!
  const regen = session.regenerateFrom(oldAssistantKey);
  assert.notEqual(regen.branch_id, DEFAULT_BRANCH_ID);
  assert.equal(regen.regenerated_from_id, oldAssistantKey);
  assert.deepEqual(session.messages.map(m => m.content), ['Draft prompt']);

  // Stale receipts from run-old MUST NOT project into the new branch!
  assert.equal(session.apply({
    name: 'assistant.delta',
    payload: { session_id: 's-fence', origin_session_id: 's-fence', run_id: 'run-old', message_id: 'old-wire', delta: ' STALE LEAK', seq: 3 },
  }), false);
  assert.equal(session.apply({
    name: 'tool.status',
    payload: { session_id: 's-fence', origin_session_id: 's-fence', run_id: 'run-old', call_id: 'c-stale', tool: 'bash', status: 'ok', result: 'stale', seq: 4 },
  }), false);
  assert.equal(session.apply({
    name: 'run.completed',
    payload: { session_id: 's-fence', origin_session_id: 's-fence', run_id: 'run-old', message_id: 'old-wire', seq: 5 },
  }), false);
  assert.equal(session.observeUiEvent({
    name: 'mimi-ui:event',
    payload: { contract: 'mimi-ui/1', type: 'tool.status', session_id: 's-fence', origin_session_id: 's-fence', run_id: 'run-old', payload: { tool: 'search', status: 'running' } },
  }), false);

  // Even restore() carrying stale run-old snapshot MUST NOT overwrite the active new branch status
  session.restore({ session_id: 's-fence', data: [] }, { run_id: 'run-old', status: 'failed', error: 'old failure' });
  assert.equal(session.status, 'idle');
  assert.deepEqual(session.messages.map(m => m.content), ['Draft prompt']);

  // Now run-new executes cleanly on the regenerated branch
  session.apply({
    name: 'run.started',
    payload: { session_id: 's-fence', origin_session_id: 's-fence', run_id: 'run-new', seq: 1 },
  });
  session.apply({
    name: 'assistant.delta',
    payload: { session_id: 's-fence', origin_session_id: 's-fence', run_id: 'run-new', message_id: 'new-wire', delta: 'Fresh regenerated answer', seq: 2 },
  });
  session.apply({
    name: 'run.completed',
    payload: { session_id: 's-fence', origin_session_id: 's-fence', run_id: 'run-new', message_id: 'new-wire', seq: 3 },
  });
  assert.equal(session.status, 'completed');
  assert.deepEqual(session.messages.map(m => m.content), ['Draft prompt', 'Fresh regenerated answer']);

  // Branch from history at the regenerated answer
  const forked = session.branchFrom(session.messages[1].presentation_key);
  assert.equal(forked.parent_message_id, session.messages[1].presentation_key);
  assert.equal(session.tree.listBranches().length, 3);

  // Original branch still has its untouched partial answer
  session.selectBranch(DEFAULT_BRANCH_ID);
  assert.deepEqual(session.messages.map(m => m.content), ['Draft prompt', 'Old branch partial']);
});

test('W03-P1-3: restore() reconstructs multi-branch tree metadata from display_metadata.ui26_message_tree_v1 alongside V16 media refs', () => {
  const session = new ChatSession('s-hist');
  session.restore({
    session_id: 's-hist',
    data: [
      {
        id: 1,
        session_id: 's-hist',
        role: 'user',
        content: 'Root question',
        display_metadata: { [TREE_META_KEY]: { branch_id: 'main', parent_message_id: null } },
      },
      {
        id: 2,
        session_id: 's-hist',
        role: 'assistant',
        content: 'Main answer',
        display_metadata: {
          [TREE_META_KEY]: { branch_id: 'main', parent_message_id: '1' },
          mimi_media_evidence_v1: {
            bindings: { 'img:001122334455': { ref: 'img:001122334455', session_id: 's-hist', image_url: 'https://example.edu/main.png' } },
          },
        },
      },
      {
        id: 3,
        session_id: 's-hist',
        role: 'user',
        content: 'Edited root question',
        display_metadata: { [TREE_META_KEY]: { branch_id: 'edit-1', parent_message_id: null, edited_from_id: '1' } },
      },
      {
        id: 4,
        session_id: 's-hist',
        role: 'assistant',
        content: 'Edited branch answer',
        display_metadata: { [TREE_META_KEY]: { branch_id: 'edit-1', parent_message_id: '3' } },
      },
    ],
  });

  // Main branch active by default with V16 media evidence intact
  assert.deepEqual(session.messages.map(m => m.content), ['Root question', 'Main answer']);
  assert.equal(session.messages[1].refs['img:001122334455'].image_url, 'https://example.edu/main.png');

  // Switch to restored edit-1 branch
  assert.equal(session.selectBranch('edit-1'), true);
  assert.deepEqual(session.messages.map(m => m.content), ['Edited root question', 'Edited branch answer']);
  assert.equal(session.messages[0].edited_from_id, '1');
  assert.equal(session.messages[1].parent_message_id, '3');

  // Direct MessageTree run conflict check: cannot rebind a run to a second branch
  const tree = new MessageTree({ sessionId: 's-direct' });
  assert.equal(tree.bindRunToBranch('r-x', 'main').ok, true);
  assert.equal(tree.bindRunToBranch('r-x', 'edit-1').ok, false);
  assert.equal(tree.canProjectRun('r-x', 'edit-1'), false);
});
