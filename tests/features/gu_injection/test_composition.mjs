import test from 'node:test';
import assert from 'node:assert/strict';
import { pathToFileURL } from 'node:url';
import { resolve } from 'node:path';
import { readFile, writeFile } from 'node:fs/promises';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { spawnSync } from 'node:child_process';
const catalogURL = pathToFileURL(resolve(process.env.U13_CATALOG));
const { createBlockStore } = await import(new URL('../genui-state.js', catalogURL));
const { createActionController, actionKind, turnText, plainBlock } = await import(pathToFileURL(resolve(process.env.U14_ACTIONS)));
const bundle = JSON.parse(await readFile(new URL('../../../prompts/genui/catalog.generated.json', import.meta.url)));

test('exported example -> U13 completion/control -> U14 ordinary next turn and copy', async () => {
  const store = createBlockStore();
  const sid='fixture-session';
  let mid='fixture-message', run='fixture-run';
  const example=bundle.examples.find(e=>e.id==='planning');
  const content='```mimi-ui\n'+example.markup+'\n```';
  const events=[];
  const event=(name,extra={})=>{
    const e={name,payload:{session_id:sid,message_id:mid,run_id:run,...extra}};
    events.push(e);return store.consume(e);
  };
  event('assistant.delta',{delta:content});
  const getBlock=()=>store.snapshot(sid,mid).blocks[0];
  const calls=[],copies=[];
  const controller=createActionController({getBlock,authorize:s=>s===sid,
    submit:async envelope=>{
      const b=getBlock(),action=b.actions[envelope.action_key];
      calls.push({...envelope,message:turnText(action.turn,b.state)});
      return {status:'accepted',session_id:sid,message_id:'fixture-next-message',run_id:'fixture-next-run'};
    },lookup:async()=>({status:'not_found'}),writeText:async text=>copies.push(text)});
  const click=(key,revision)=>controller.click({dataset:{sessionId:sid,messageId:mid,blockId:'ui_0',k:key,stateRevision:String(revision)}});
  await assert.rejects(click('not-yet-enabled',0),/完成|校验/);
  event('assistant.completed',{content});
  assert.equal(getBlock().actions_enabled,false);
  event('run.completed');
  assert.equal(getBlock().valid,true);
  store.setControl(sid,mid,'ui_0','hours',4,0);
  const b=getBlock(),turnKey=Object.keys(b.actions).find(k=>actionKind(b.actions[k])==='turn');
  await assert.rejects(click(turnKey,0),/状态已更新/);
  const receipt=await click(turnKey,b.state_revision);
  assert.equal(receipt.status,'accepted');
  assert.match(calls[0].message,/每天 4 小时/);
  assert.equal(calls[0].session_id,sid);
  assert.equal(calls[0].state_revision,1);
  assert.match(plainBlock(b),/可以回复以下完整文字/);
  const comparison=bundle.examples.find(e=>e.id==='comparison');
  mid='fixture-comparison-message';run='fixture-comparison-run';
  event('assistant.completed',{content:'```mimi-ui\n'+comparison.markup+'\n```'});
  event('run.completed');
  const copyBlock=getBlock(),copyKey=Object.keys(copyBlock.actions).find(k=>actionKind(copyBlock.actions[k])==='copy');
  assert.equal((await click(copyKey,copyBlock.state_revision)).status,'copied');
  assert.deepEqual(copies,['当前选择：短篇']);
  assert.equal(calls.length,1);
  const promptCapture=JSON.parse(await readFile(new URL('../../../tests/fixtures/genui-injection/prompt-capture.json', import.meta.url)));
  const trace={evidence_level:'fixture_no_model_no_network',
    native_body:{instructions:promptCapture.run_kwargs.ephemeral_system_prompt},events};
  const traceURL=new URL('../../../tests/fixtures/genui-injection/captured-turn.fixture.json', import.meta.url);
  await writeFile(traceURL,JSON.stringify(trace,null,2)+'\n');
  const script=new URL('./verify-captured-turn.mjs',import.meta.url).pathname;
  const result=spawnSync(process.execPath,[script,'--catalog',process.env.U13_CATALOG,'--capture',traceURL.pathname],{encoding:'utf8'});
  assert.equal(result.status,0,result.stderr);
  const directory=await mkdtemp(join(tmpdir(),'u26-incomplete-'));
  try {
    const path=join(directory,'incomplete.json');
    await writeFile(path,JSON.stringify({...trace,events:events.filter(e=>e.name!=='run.completed')}));
    const invalid=spawnSync(process.execPath,[script,'--catalog',process.env.U13_CATALOG,'--capture',path],{encoding:'utf8'});
    assert.equal(invalid.status,1,'capture verifier must reject missing successful terminals');
  } finally {await rm(directory,{recursive:true,force:true})}
  await writeFile(new URL('../../../tests/fixtures/genui-injection/composition-capture.json', import.meta.url),
    JSON.stringify({evidence_level:'fixture_actual_U13_U14_no_model_no_network',catalog_version:bundle.catalog_version,
      turn:calls[0],copy:copies[0],receipt},null,2)+'\n');
});
