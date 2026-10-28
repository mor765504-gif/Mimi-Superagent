import test from 'node:test';
import assert from 'node:assert/strict';
import {createAnswers, answersHTML} from '../../../../web/features/enterprise_finance/answers.js';
const cell = {document_id:'doc', revision:'r1', page:1, table:1, row:1, column:1, text:'<unsafe>', verification_status:'unverified'};
test('waiting, failure, recovery, conflict and revision binding', async () => {
  let resolve; let mode = 'wait';
  const port = {ask: () => mode === 'wait' ? new Promise(r => resolve=r) : Promise.resolve({outcome:'success',payload:{revision:'r1', answer:'ok',citations:[cell]}}), exportRevision: async () => ({outcome:'conflict',reason:'stale'})};
  const c = createAnswers(port); c.setRevision('r1');
  const pending = c.ask('question'); assert.equal(c.state.status,'waiting');
  resolve({outcome:'failure',reason:'offline'}); await pending; assert.equal(c.state.status,'failure');
  mode='success'; await c.ask('question'); assert.equal(c.state.status,'success'); assert.match(answersHTML(c.state), /&lt;unsafe&gt;/);
  await c.export('key'); assert.equal(c.state.status,'conflict'); assert.equal(c.state.message,'stale');
  c.setRevision('r2'); assert.equal(c.state.answer,null); await c.ask('q'); assert.equal(c.state.status,'error');
});
test('same export idempotency key is passed to fixture on retry', async () => {
  const seen=[]; const port={ask:async()=>({outcome:'success',payload:{revision:'r1',answer:'a',citations:[cell]}}),exportRevision:async req=>{seen.push(req);return {outcome:'success',payload:{revision:'r1',export_id:'e1'}}}};
  const c=createAnswers(port); c.setRevision('r1'); await c.ask('q'); await c.export('same'); await c.export('same'); assert.deepEqual(seen,[{revision:'r1',idempotencyKey:'same'},{revision:'r1',idempotencyKey:'same'}]); assert.equal(c.state.exportResult.export_id,'e1');
});
for (const outcome of ['failure', 'conflict']) {
  test(`a new question clears the previous answer and export before ${outcome}`, async () => {
    let resolve; let asks = 0; let exports = 0;
    const port = {
      ask: () => ++asks === 1
        ? Promise.resolve({outcome:'success',payload:{revision:'r1',answer:'old answer',citations:[cell]}})
        : new Promise(r => { resolve = r; }),
      exportRevision: async () => { exports++; return {outcome:'success',payload:{revision:'r1',export_id:'old export'}}; }
    };
    const c = createAnswers(port); c.setRevision('r1');
    await c.ask('first'); await c.export('key');
    assert.match(answersHTML(c.state), /old answer/); assert.match(answersHTML(c.state), /old export/);
    const pending = c.ask('second');
    assert.equal(c.state.answer, null); assert.equal(c.state.exportResult, null);
    assert.doesNotMatch(answersHTML(c.state), /old answer|old export|data-finance-export/);
    resolve({outcome,reason:'new question failed'}); await pending;
    assert.equal(c.state.status, outcome); assert.equal(c.state.answer, null); assert.equal(c.state.exportResult, null);
    assert.doesNotMatch(answersHTML(c.state), /old answer|old export|data-finance-export/);
    await c.export('another-key'); assert.equal(exports, 1); assert.equal(c.state.status, 'error');
  });
}
