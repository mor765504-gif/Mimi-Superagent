// Narrow virtual-clock checks of the actual driver setup/helper/call sites.
// No browser, backend, model, token or remote transport is substituted as live.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import { parseArgs } from 'node:util';
import vm from 'node:vm';

const source=await readFile(new URL('./native-browser-check.mjs',import.meta.url),'utf8');
const setup=source.slice(source.indexOf('const {values:args}='),source.indexOf("let base="));
const helper=source.slice(source.indexOf('const bootstrap=[];'),source.indexOf('function start('));
const initial=source.slice(source.indexOf(" await cdp('Page.navigate'"),source.indexOf(" if(external)await check('external cookie"));
const reload=source.slice(source.indexOf(" await cdp('Page.reload'"),source.indexOf(" await check('native history"));
assert.ok(setup&&helper&&initial&&reload,'actual driver sections must exist');

function config(argv=[]){
 return vm.runInNewContext(`${setup}\n({readinessTimeoutMs,external})`,{
  parseArgs:options=>parseArgs({...options,args:argv}),
 });
}
const externalArgs=['--external-base-url','http://127.0.0.1:18265'];

async function run(section,{timeoutMs=config(externalArgs).readinessTimeoutMs,readyAt=Infinity,partial=null,diagnosticError=false}={}){
 let now=0;
 const operations=[],checks=[];
 const complete={ready:true,mounted:Array.from({length:25},(_,i)=>`feature-${i}`),failed:[],ctx:{dispatch:async(action)=>{operations.push(action);}}};
 const window={get ui26(){return now>=readyAt?complete:partial;}};
 const page=vm.createContext({window,document:{readyState:'complete',querySelector:()=>({getAttribute:()=>null})},
  performance:{getEntriesByType:()=>[{name:'http://127.0.0.1/web/features/preferences/feature.js?private=excluded'}]},URL});
 const result=await vm.runInNewContext(`(async()=>{${helper}\ntry{${section}\nreturn {bootstrap,failure:null};}catch(error){return {bootstrap,failure:error.message};}})()`,{
  readinessTimeoutMs:timeoutMs,performance:{now:()=>now},delay:async ms=>{now+=ms;},
  cdp:async method=>{operations.push(method);},base:'http://127.0.0.1:18265',checks,
  evaluate:async expression=>{
   if(diagnosticError&&expression.startsWith('({documentReadyState:'))throw Error('diagnostic unavailable');
   return vm.runInContext(expression,page);
  },
 });
 return {...JSON.parse(JSON.stringify(result)),now,operations,checks};
}

test('CLI defaults and positive bounded override validate before FD/setup',()=>{
 assert.equal(config().readinessTimeoutMs,20000);
 assert.equal(config(externalArgs).readinessTimeoutMs,120000);
 for(const ms of ['1','120000','300000'])assert.equal(config([...externalArgs,`--readiness-timeout-ms=${ms}`]).readinessTimeoutMs,Number(ms));
 for(const ms of ['0','-1','1.5','300001','Infinity','NaN',''])assert.throws(()=>config([...externalArgs,`--readiness-timeout-ms=${ms}`]),/integer from 1 through 300000/);
});

test('external initial setup waits past the old 20s budget before any ctx action',async()=>{
 const r=await run(initial,{readyAt:30100});
 assert.equal(r.failure,null);
 assert.equal(r.bootstrap[0].elapsedMs,30100);
 assert.equal(r.checks[0].name,'all 25 features mount on full-native host');
 assert.equal(r.checks[0].status,'PASS');
 assert.deepEqual(r.operations,['Page.navigate','view','chat:open']);
});

test('initial timeout stops before product assertions/ctx/chat and records observed module progress',async()=>{
 const r=await run(initial);
 assert.match(r.failure,/TEST_HARNESS bootstrap readiness timeout \(initial, 120000 ms\)/);
 assert.equal(r.now,120000);
 assert.deepEqual(r.operations,['Page.navigate']);
 assert.deepEqual(r.checks,[]);
 const state=r.bootstrap[0].observed;
 assert.equal(state.ui26Present,false);
 assert.equal(state.ready,false);
 assert.equal(state.failed,null); // Unpublished bootstrap state is not a failed feature.
 assert.deepEqual(state.completedModules,['/web/features/preferences/feature.js']);
});

test('local 20s budget and explicit short budget also stop rather than falling through',async()=>{
 for(const timeoutMs of [config().readinessTimeoutMs,250]){
  const r=await run(initial,{timeoutMs,readyAt:30100});
  assert.ok(r.failure);
  assert.equal(r.now,timeoutMs);
  assert.deepEqual(r.operations,['Page.navigate']);
 }
});

test('reload uses the external budget and blocks history ctx actions on timeout',async()=>{
 const delayed=await run(reload,{readyAt:30100});
 assert.equal(delayed.failure,null);
 assert.equal(delayed.bootstrap[0].phase,'reload');
 assert.deepEqual(delayed.operations,['Page.reload','chat:open']);
 const timeout=await run(reload);
 assert.match(timeout.failure,/timeout \(reload, 120000 ms\)/);
 assert.deepEqual(timeout.operations,['Page.reload']);
});

test('truthy readiness is insufficient and available failed modules are retained',async()=>{
 const r=await run(initial,{partial:{ready:'loading',mounted:['one'],failed:['broken-module']}});
 assert.ok(r.failure);
 assert.equal(r.bootstrap[0].observed.ready,false);
 assert.deepEqual(r.bootstrap[0].observed.failed,['broken-module']);
 assert.deepEqual(r.operations,['Page.navigate']);
});

test('unavailable diagnostics preserve the timeout and fail closed',async()=>{
 const r=await run(initial,{diagnosticError:true});
 assert.match(r.failure,/bootstrap readiness timeout/);
 assert.equal(r.bootstrap[0].observationError,'diagnostic unavailable');
 assert.deepEqual(r.operations,['Page.navigate']);
});
