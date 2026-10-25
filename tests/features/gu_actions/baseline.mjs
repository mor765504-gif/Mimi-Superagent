// Read-only regression demonstration against the direct U13 producer.
import assert from 'node:assert/strict';
import { pathToFileURL } from 'node:url';
const root=process.env.UI26_U13_ROOT;
if(!root)throw Error('UI26_U13_ROOT required');
const {createBlockStore}=await import(pathToFileURL(root+'/web/shared/genui-state.js'));
const s=createBlockStore();
const p={session_id:'s',message_id:'m',run_id:'r'};
s.consume({name:'assistant.completed',payload:{...p,content:'```mimi-ui\n<Actions><Button turn="安排实际阅读计划">开始</Button></Actions>\n```'}});
s.consume({name:'run.completed',payload:p});
const b=s.snapshot('s','m').blocks[0];
console.log(b.plain_text);
assert.match(b.plain_text,/安排实际阅读计划/,'Native title-only projection loses the actual command');
