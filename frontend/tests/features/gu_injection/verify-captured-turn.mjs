#!/usr/bin/env node
// C0 capture check only: never sends, infers provenance or grants live acceptance.
// Input {native_body,events}; native_body is the observed outgoing Hermes session
// body after injection, events are actual U01 {name,payload} events from that turn.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
const args=process.argv.slice(2), arg=name=>args[args.indexOf(name)+1];
for(const name of ['--catalog','--capture']) assert.ok(args.includes(name),name+' required');
const catalogURL=pathToFileURL(resolve(arg('--catalog')));
const {CATALOG_VERSION}=await import(catalogURL);
const {createBlockStore}=await import(new URL('../genui-state.js',catalogURL));
const capture=JSON.parse(await readFile(arg('--capture'),'utf8'));
const prompt=capture.native_body?.system_message||capture.native_body?.instructions||'';
assert.ok(prompt.includes('"catalog_version":"'+CATALOG_VERSION+'"'),'actual injected version missing');
assert.ok(prompt.includes('"supports_ui":true'),'capture is not a UI capable turn');
const store=createBlockStore();
for(const event of capture.events) store.consume(event);
const messages=store.all();
assert.ok(messages.length,'native session/message/run events required');
const blocks=messages.flatMap(m=>m.blocks);
assert.ok(blocks.length,'actual model produced no mimi-ui block');
for(const block of blocks) {
  assert.equal(block.catalog_version,CATALOG_VERSION);
  assert.equal(block.valid,true,block.diagnostics.join('; '));
  assert.equal(block.actions_enabled,true,'successful complete terminal required');
}
console.log(JSON.stringify({status:'PASS',stage:'captured_turn_structure_only',catalog_version:CATALOG_VERSION,
  identities:messages.map(m=>({session_id:m.session_id,message_id:m.message_id,run_id:m.run_id})),
  blocks:blocks.length,provenance:'C0 must independently establish actual model/channel provenance and observe control -> next turn; this script does not certify live acceptance'}));
