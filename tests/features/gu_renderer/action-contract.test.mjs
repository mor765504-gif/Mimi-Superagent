import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { compileBlock } from '../../../web/shared/genui/blocks.js';
import { CATALOG_VERSION } from '../../../web/shared/genui/catalog.js';
import { guHTML } from '../../../web/shared/genui/renderer.js';
import { actionKind, createActionController, plainBlock } from '../../../web/features/gu_actions/actions.js';

const compile = (raw_markup, extra={}) => compileBlock({raw_markup, session_id:'s', message_id:'m', block_id:'ui_0',
  state_revision:0, catalog_version:CATALOG_VERSION, status:'complete', closed:true, ...extra});

test('dual-kind, missing-kind and evaluated invalid types fail before presentation/execution', async () => {
  for (const raw of ['<Button turn="go" copy="copy">x</Button>', '<Button>x</Button>',
    '<Button turn={7}>x</Button>', '<Button copy={false}>x</Button>', '<Button turn>x</Button>']) {
    // The oracle is U14's actual actionKind applied to the native renderer's evaluated declarations.
    const m={id:'probe', ui:{src:raw, S:{__cl:{}}, done:false}};
    guHTML(m);
    assert.ok(m.ui.diag.length || Object.values(m.ui.acts).some(action => {
      try { actionKind(action); return false; } catch { return true; }
    }), raw);
    const b=compile(`<Card><Actions>${raw}<Button turn="valid neighbor">ok</Button></Actions><App><p>inert</p></App></Card>`);
    assert.equal(b.valid,false,raw); assert.equal(b.actions_enabled,false,raw);
    assert.ok(b.diagnostics.length,raw); assert.deepEqual(b.actions,{});
    const buttons=b.html.match(/<button\b[^>]*>/g);
    assert.equal(buttons.length,2); assert.ok(buttons.every(tag => / disabled(?:\s|>)/.test(tag)),raw);
    assert.doesNotMatch(b.html,/<iframe\b/); assert.match(b.html,/纯文本降级/);
    assert.equal(b.plain_text,b.raw_markup);
    assert.match(plainBlock(b),/动作不可用/);
    assert.doesNotMatch(plainBlock(b),/可以回复以下完整文字|可复制内容|可以回我：|在面板里打开可以直接点/);
    let effects=0;
    const controller=createActionController({getBlock:()=>b, authorize:()=>true,
      submit:async()=>{effects++}, lookup:async()=>{effects++}, writeText:async()=>{effects++}});
    for (const k of ['k.0.0.0','k.0.0.1']) {
      await assert.rejects(controller.click({dataset:{sessionId:'s',messageId:'m',blockId:'ui_0',stateRevision:'0',k}}),/UI 校验失败/);
    }
    assert.equal(effects,0);
  }
});

test('U14 diagnostic is visible and escaped in invalid block fallback', () => {
  let message;
  try { actionKind({turn:'go',copy:'copy'}); } catch (error) { message=error.message; }
  const b=compile('<Button turn="go" copy="copy">x</Button>');
  assert.ok(b.diagnostics.some(d => d.includes(message)));
  assert.ok(b.html.includes(message)); assert.match(b.html,/&lt;Button/);
});

test('valid evaluated turn/copy, interpolation and empty strings retain U14 semantics', async () => {
  for (const [raw, kind, value] of [
    ['<Button turn="Use {h}">go</Button>','turn','Use 3'],
    ['<Button copy="Copy {h}">copy</Button>','copy','Copy 3'],
    ['<Button turn={h > 2 ? \'go\' : \'wait\'}>go</Button>','turn','go'],
    ['<Button copy="">copy</Button>','copy',''],
  ]) {
    const b=compile(raw,{state:{h:3,__cl:{}}});
    assert.equal(b.valid,true); assert.equal(b.actions_enabled,true); assert.deepEqual(b.diagnostics,[]);
    const [key,action]=Object.entries(b.actions)[0];
    assert.equal(actionKind(action),kind); assert.equal(action[kind],value);
    assert.doesNotMatch(b.html,/<button\b[^>]* disabled/);
    const sent=[],copied=[];
    const controller=createActionController({getBlock:()=>b,authorize:()=>true,
      submit:async e=>{sent.push(e);return {status:'fixture-captured'}},lookup:()=>assert.fail('unexpected lookup'),writeText:async t=>copied.push(t)});
    await controller.click({dataset:{sessionId:'s',messageId:'m',blockId:'ui_0',stateRevision:'0',k:key}});
    assert.equal(sent.length,kind==='turn'?1:0); assert.deepEqual(copied,kind==='copy'?[value]:[]);
    assert.match(plainBlock(b),kind==='turn'?/可以回复以下完整文字/:/可复制内容/);
  }
});

test('validation follows evaluated declarations and retains conditional/terminal gates', () => {
  const raw='<Button turn={h > 0 ? \'go\' : 7}>go</Button>';
  assert.equal(compile(raw,{state:{h:0,__cl:{}}}).valid,false);
  assert.equal(compile(raw,{state:{h:1,__cl:{}}}).valid,true);
  const hidden=compile('<If test="false"><Button turn="go" copy="copy">hidden</Button></If><Text>ok</Text>');
  assert.equal(hidden.valid,true); assert.deepEqual(hidden.actions,{});
  for (const status of ['streaming','incomplete','failed','cancelled','interrupted']) {
    const b=compile('<Button turn="go">go</Button>',{status});
    assert.equal(b.valid,true); assert.equal(b.actions_enabled,false); assert.deepEqual(b.actions,{});
    assert.match(b.html,/<button\b[^>]* disabled/);
  }
});

test('unchanged U26 exporter examples and generated artifacts match repaired U13 exactly', async () => {
  const root=resolve(process.env.UI26_U26_ROOT || new URL('../../../',import.meta.url).pathname);
  const {exportCatalog}=await import(pathToFileURL(resolve(root,'tools/export-genui-catalog.mjs')).href);
  const result=await exportCatalog(new URL('../../../web/shared/genui/catalog.js',import.meta.url).pathname,
    new URL('../../../web/features/gu_actions/actions.js',import.meta.url).pathname);
  assert.equal(result.bundle.examples.length,3);
  assert.equal(result.serialized,await readFile(resolve(root,'prompts/genui/catalog.generated.json'),'utf8'));
  assert.equal(result.markdown,await readFile(resolve(root,'prompts/genui/catalog.generated.md'),'utf8'));
});
