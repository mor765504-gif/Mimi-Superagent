import test from 'node:test';import assert from 'node:assert/strict';
import {displayableMessage,toolActivityParts} from '../../../web/features/target_role/feature.js';
test('tool-only activity is visible, empty placeholders are not, final text remains',()=>{
 assert.equal(displayableMessage({role:'assistant',content:null}),false);
 assert.equal(displayableMessage({role:'assistant',content:null,tool_calls:[{id:'call'}]}),true);
 assert.equal(displayableMessage({role:'assistant',content:'',ui:{record:{text:'',blocks:[]}},tool_calls:[{id:'call'}]}),true);
 assert.equal(displayableMessage({role:'assistant',content:'',ui:{record:{text:'',blocks:[]}}}),false);
 assert.equal(displayableMessage({role:'assistant',content:'最终回复'}),true);
});
test('tool outputs associate only after their own call and within their own session',()=>{
 const first={role:'assistant',session_id:'a',presentation_key:'one',tool_calls:[{id:'same',function:{name:'search',arguments:'{}'}}]};
 const second={role:'assistant',session_id:'a',presentation_key:'two',tool_calls:[{id:'same',function:{name:'search',arguments:'{}'}}]};
 const rows=[first,{role:'tool',session_id:'a',tool_call_id:'same',content:'first'},second,{role:'tool',session_id:'b',tool_call_id:'same',content:'other'}, {role:'tool',session_id:'a',tool_call_id:'same',content:'second'}];
 assert.equal(toolActivityParts(first,rows)[0].result,'first');assert.equal(toolActivityParts(second,rows)[0].result,'second');
 assert.equal(toolActivityParts({...second,presentation_key:'missing'},rows)[0].result,undefined);
 assert.equal(toolActivityParts(first,[first,{role:'user',session_id:'a'},{role:'tool',session_id:'a',tool_call_id:'same',content:'later'}])[0].result,undefined);
});
