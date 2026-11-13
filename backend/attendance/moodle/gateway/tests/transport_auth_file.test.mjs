import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn, execFileSync } from 'node:child_process';
import { constants, fstatSync, readdirSync, statSync } from 'node:fs';
import { chmod, mkdir, open, symlink, writeFile } from 'node:fs/promises';
import { baseUrl, privateFixture, state, html, identityHTML } from './fixtures/transport/helpers.mjs';

// Override only for a bounded RED run against a preserved source snapshot.
const moduleURL=process.env.MOODLE_TRANSPORT_TEST_MODULE ?? new URL('../transport.mjs',import.meta.url).href;
const {createTransport}=await import(moduleURL);
function ownedDescriptors(ref) {
  const target=statSync(ref);
  return readdirSync('/dev/fd').filter(fd=>{
    try {const entry=fstatSync(Number(fd));return entry.dev===target.dev && entry.ino===target.ino;} catch {return false;}
  });
}
function bounded(promise,ms,label) {
  let timer;
  return Promise.race([promise,new Promise((_,reject)=>{timer=setTimeout(()=>reject(new Error(label)),ms);})]).finally(()=>clearTimeout(timer));
}
async function fifoChild() {
  const {createTransport}=await import(process.argv[1]);
  const {fstatSync,readdirSync,statSync}=await import('node:fs');
  const ref=process.argv[2],target=statSync(ref);
  let fetches=0,completed=false,value;
  const start=performance.now();
  const read=()=>createTransport({authStateRef:ref,baseUrl:'https://moodle.example.test',policy:{timeoutMs:20},fetchImpl:async()=>{fetches++;throw new Error('unexpected HTTP');}}).read('identity');
  const pending=read().then(result=>{completed=true;value=result;});
  let timer;
  await Promise.race([pending,new Promise(resolve=>{timer=setTimeout(resolve,150);})]);
  clearTimeout(timer);
  const elapsedMs=performance.now()-start;
  const outcomes=[];
  if(completed) for(let i=0;i<16;i++) outcomes.push((await read()).error?.code);
  const descriptors=readdirSync('/dev/fd').filter(fd=>{
    try {const entry=fstatSync(Number(fd));return entry.dev===target.dev && entry.ino===target.ino;} catch {return false;}
  });
  process.send({completed,value,elapsedMs,fetches,outcomes,descriptors});
  process.exitCode=completed?0:2;
  process.disconnect();
}

test('A12 private FIFO auth read is bounded, refuses HTTP, closes FDs and exits',async t=>{
  const {dir}=await privateFixture(t);
  await chmod(dir,0o700);
  const ref=`${dir}/auth.fifo`;
  execFileSync('mkfifo',['-m','600',ref]);
  assert.equal(statSync(ref).uid,process.getuid());
  assert.equal(statSync(ref).mode & 0o777,0o600);
  const child=spawn(process.execPath,['--input-type=module','-e',`(${fifoChild.toString()})().catch(error=>{console.error(error);process.exitCode=1;process.disconnect?.();});`,moduleURL,ref],{
    env:{PATH:process.env.PATH},stdio:['ignore','pipe','pipe','ipc']
  });
  let stderr='',closed=false,writerOpened=false,killed=false,writerError=null;
  child.stdout.resume();child.stderr.on('data',data=>{stderr+=data;});
  const exit=new Promise(resolve=>child.once('close',(code,signal)=>{closed=true;resolve({code,signal});}));
  const message=new Promise((resolve,reject)=>{child.once('message',resolve);child.once('error',reject);child.once('close',()=>reject(new Error(`child closed before report ${stderr}`)));});
  let report,termination;
  try {
    report=await bounded(message,1500,'FIFO child observation timed out');
    if(report.completed) termination=await bounded(exit,600,'FIFO child failed to exit');
  } finally {
    // A RED candidate may still own a blocking reader. Open only our FIFO's
    // writer, nonblocking, to release it before waiting for the owned child.
    if(!closed) {
      let writer;
      try {writer=await open(ref,constants.O_WRONLY | constants.O_NONBLOCK | constants.O_NOFOLLOW);writerOpened=true;}
      catch(error) {writerError=error.code;}
      finally {await writer?.close();}
      try {termination=await bounded(exit,600,'owned FIFO reader did not exit after release');}
      catch {killed=true;child.kill('SIGKILL');termination=await bounded(exit,600,'owned child was not reaped');}
    }
    t.diagnostic(JSON.stringify({report,termination,writerOpened,writerError,killed,reaped:closed,stderr}));
  }
  assert.equal(closed,true,'owned child was reaped');
  assert.equal(report.completed,true,'read(identity) must finish before the 150ms observation timeout');
  assert.equal(report.value.outcome,'login_required');
  assert.equal(report.value.error.code,'auth_unavailable');
  assert.equal(report.fetches,0);
  assert.deepEqual(report.outcomes,Array(16).fill('auth_unavailable'));
  assert.deepEqual(report.descriptors,[],'all FIFO descriptors must be closed');
  assert.deepEqual(termination,{code:0,signal:null});
  assert.equal(killed,false);
});

test('A12 regular auth preserves validation and closes success and rejection FDs',async t=>{
  const {dir,ref}=await privateFixture(t);
  const link=`${dir}/link`,directory=`${dir}/directory`;
  await symlink(ref,link);await mkdir(directory,{mode:0o700});
  const cases=[
    {name:'regular',data:state(),outcome:'ok',code:null,fetches:1},
    {name:'malformed',text:'{',outcome:'login_required',code:'auth_unavailable'},
    {name:'mode',mode:0o640,data:state(),outcome:'login_required',code:'auth_unavailable'},
    {name:'origin',data:state({origin:'https://other.example.test'}),outcome:'denied',code:'auth_scope_mismatch'},
    {name:'account',data:state(),policy:{expectedUserid:43},outcome:'denied',code:'account_mismatch'},
    {name:'age',data:state(),policy:{authMaxAgeMs:1,now:()=>Date.now()+10000},outcome:'login_required',code:'session_expired'},
    {name:'shape',data:state({userid:0}),outcome:'login_required',code:'auth_unavailable'},
    {name:'oversize',text:' '.repeat(1024*1024+1),outcome:'login_required',code:'auth_unavailable'},
    {name:'symlink',path:link,data:state(),outcome:'login_required',code:'auth_unavailable'},
    {name:'directory',path:directory,data:state(),outcome:'login_required',code:'auth_unavailable'}
  ];
  for(const entry of cases) {
    for(let attempt=0;attempt<4;attempt++) {
      await writeFile(ref,entry.text??JSON.stringify(entry.data));await chmod(ref,entry.mode??0o600);
      let fetches=0;
      const client=createTransport({authStateRef:entry.path??ref,baseUrl,policy:entry.policy,fetchImpl:async()=>{fetches++;return html(identityHTML);}});
      const value=await client.read('identity');
      assert.equal(value.outcome,entry.outcome,entry.name);
      assert.equal(value.error?.code??null,entry.code,entry.name);
      assert.equal(fetches,entry.fetches??0,entry.name);
      if(entry.name==='regular') assert.deepEqual(value.data,{userid:42});
      assert.deepEqual(ownedDescriptors(entry.path??ref),[],`${entry.name} closes its FD`);
    }
  }
});
