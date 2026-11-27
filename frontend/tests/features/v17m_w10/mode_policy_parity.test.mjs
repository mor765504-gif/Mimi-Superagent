import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, '../../../..');
const PREFERRED_PY = '/Users/jeonchoi/Dev/vnext15-runtime/venv-py312/bin/python';
const PYTHON = existsSync(PREFERRED_PY) ? PREFERRED_PY : 'python3';

function runPyJson(snippet) {
  const out = execFileSync(PYTHON, ['-c', snippet], {
    cwd: REPO_ROOT,
    env: {
      ...process.env,
      PYTHONPATH: REPO_ROOT,
      PYTHONDONTWRITEBYTECODE: '1',
      TMPDIR: '/private/tmp',
    },
    encoding: 'utf8',
  });
  return JSON.parse(out);
}

test('V17M-W10 mode_policy & brainstorm handoff match frozen S3/S6 wire schemas', () => {
  const payload = runPyJson(`
import json
from deploy.hermes.plugins.mimi_tavern.mode_policy import MODES, build_mode_guidance
from deploy.hermes.plugins.mimi_tavern.brainstorm_state import BrainstormWorkspace

g_direct = build_mode_guidance("normal", explicit_question="Summarize these notes")
g_stuck = build_mode_guidance("study", stuck_count=2, explicit_question="Still confused")
g_push = build_mode_guidance("brainstorm", explicit_question="I don't accept your taxonomy")

ws = BrainstormWorkspace("sess-js-parity")
br = ws.open_branch("Customer prepay runway", branch_path="main", message_id="m-10", turn_number=1)
ws.record_user_statement("Keep dilution low for 6 months", branch_path="main", message_id="m-10", turn_number=1)
h = ws.propose_hypothesis("Tentative bridge option", branch_id=br.branch_id, message_id="m-11", turn_number=1)
ws.reject_label("Preset Stage Taxonomy", turn_number=1)
handoff = ws.promote_branch(
    br.branch_id,
    target_mode="normal",
    execution_goal="Draft customer prepayment terms",
    objects=[{"kind": "source", "ref_id": "src:1", "version": "v1", "title": "Runway"}],
    turn_number=2,
)
print(json.dumps({
    "modes": list(MODES),
    "g_direct": g_direct,
    "g_stuck": g_stuck,
    "g_push": g_push,
    "handoff": handoff,
    "ltm_candidates": ws.export_long_term_memory_candidates(),
}, ensure_ascii=False))
`);

  assert.deepEqual(payload.modes, ['normal', 'brainstorm', 'study']);
  assert.equal(payload.g_direct.schema_version, 'v17m-response-mode-policy/1');
  assert.equal(payload.g_direct.approach, 'direct_answer');
  assert.equal(payload.g_direct.constraints.max_questions_per_turn, 0);
  assert.deepEqual(payload.g_direct.permissions_granted, []);
  assert.equal(payload.g_direct.extra_llm_calls, 0);
  assert.equal(payload.g_direct.spawns_mimi_air, false);

  assert.equal(payload.g_stuck.approach, 'explanation_and_worked_example');
  assert.equal(payload.g_push.approach, 'acknowledge_and_pivot');

  const tc = payload.handoff.turn_context;
  assert.equal(tc.schema_version, 'v17m-turn-context/1');
  assert.ok(payload.modes.includes(tc.mode));
  assert.equal(tc.origin.session_id, 'sess-js-parity');
  assert.equal(tc.origin.branch_path, 'main');
  assert.equal(tc.origin.message_id, 'm-10');
  assert.equal(tc.draft_state, null);
  assert.equal(tc.objects.length, 1);
  assert.equal(tc.confirmed_state.excluded_tentative_hypotheses_count, 1);
  assert.equal(tc.confirmed_state.long_term_memory_written, false);
  assert.deepEqual(payload.ltm_candidates, []);
});
