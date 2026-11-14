import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {createServer} from 'node:net';
import vm from 'node:vm';
import {fileURLToPath} from 'node:url';
import {ChatSession} from '../../web/shared/chat/session.js';
import renderer, {getRenderer} from '../../web/features/gu_renderer/feature.js';
import {makeScenario} from './workload.mjs';

test('final historical App restores its seeded Core identity through U01 and U13', {timeout:30000}, async t => {
  const root=fileURLToPath(new URL('../../../', import.meta.url));
  const source=await readFile(new URL('./final-workload.mjs', import.meta.url), 'utf8');
  // Execute the fixture's actual history construction and Core event seed.
  const appDeclaration=source.match(/^const appSource=.*;$/m)?.[0];
  const start=source.indexOf('history=scenario.history.map');
  const end=source.indexOf('mounted=await mountShellFixture', start);
  assert.ok(appDeclaration && start>=0 && end>start);

  const reservation=createServer();
  reservation.listen(0, '127.0.0.1');
  await once(reservation, 'listening');
  const port=reservation.address().port;
  await new Promise(resolve=>reservation.close(resolve));
  const server=spawn('python3', ['-B', fileURLToPath(new URL('./integrated_server.py', import.meta.url)),
    '--root', root, '--port', String(port)], {env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'}, stdio:['ignore','ignore','pipe']});
  let stderr='';
  server.stderr.on('data', chunk=>{stderr+=chunk;});
  t.after(async()=>{
    if(server.exitCode===null && server.signalCode===null){
      const exited=once(server, 'exit');
      server.kill('SIGTERM');
      await exited;
    }
  });
  const base=`http://127.0.0.1:${port}`;
  const http=async(url, options={})=>{
    const response=await fetch(base+url, {...options, headers:{'content-type':'application/json'},
      body:options.body===undefined?undefined:JSON.stringify(options.body)});
    const body=await response.json();
    assert.equal(response.status, 200, JSON.stringify(body));
    return body;
  };
  const deadline=Date.now()+10000;
  for(;;){
    assert.equal(server.exitCode, null, stderr);
    try {await http('/d/counts');break;}
    catch(error){
      if(Date.now()>=deadline)throw error;
      await new Promise(resolve=>setTimeout(resolve, 25));
    }
  }
  await http('/d/reset', {method:'POST'});
  const history=await vm.runInNewContext(`(async()=>{${appDeclaration}\nlet history;${source.slice(start,end)}return history;})()`,
    {scenario:makeScenario(10000,50), http});
  assert.equal(history.length, 200);
  const {records}=await http('/api/features/gu_renderer/blocks?session_id=s');
  assert.equal(records.length, 1);
  const canonical=records[0];
  assert.equal(canonical.run_id, 'app-r');
  assert.equal(canonical.stream_message_id, 'app-wire');
  assert.equal(canonical.message_id, 'app-native');
  assert.equal(canonical.terminal, 'completed');
  assert.equal(canonical.content, history[199].content);

  async function restore(rows, verify){
    const listeners=new Map(), toasts=[], calls=[];
    const values={THREADS:{mimi:[]}, view:'elsewhere', guHTML:()=>'', guSrcHTML:()=>'', guPlainText:()=>'', renderThread:()=>{}};
    let readback;
    const ctx={root:{querySelectorAll:()=>[]},
      http:url=>{calls.push(url);readback=http(url);return readback;},
      auth:{authenticated:true,principal:'test',allowed_sessions:['s']}, ui:{toast:message=>toasts.push(message)},
      prototype:{get:key=>values[key],set:(key,value)=>values[key]=value,call:(key,...args)=>values[key](...args)},
      on:(name,fn)=>{listeners.set(name,fn);return()=>listeners.delete(name);},
      emit:(name,payload)=>listeners.get(name)?.(payload)};
    const unmount=renderer.mount(ctx), session=new ChatSession('s');
    try {
      for(let attempt=0;attempt<2;attempt++){
        session.restore({session_id:'s',data:rows});
        ctx.emit('chat:history',{session_id:'s',messages:session.messages});
        await readback;
        await new Promise(resolve=>setImmediate(resolve));
        assert.equal(session.messages.length, 200);
        assert.equal(calls.at(-1), '/api/features/gu_renderer/blocks?session_id=s');
        verify(session.messages[199], getRenderer(ctx).snapshot('s','app-native'), toasts);
      }
      assert.equal(calls.length, 2);
    } finally {unmount();}
  }

  const missingLink=structuredClone(history);
  delete missingLink[199].native_message_identity;
  await restore(missingLink, (row,record,toasts)=>{
    assert.equal(row.run_id, undefined);
    assert.equal(row.stream_message_id, null);
    assert.match(toasts.at(-1), /History identity conflict/);
    assert.equal(record.run_id, null);
    assert.equal(record.blocks[0].status, 'streaming');
    assert.match(record.blocks[0].html, /gu-app-wait/);
    assert.doesNotMatch(record.blocks[0].html, /<iframe/);
  });

  await restore(history, (row,record,toasts)=>{
    assert.equal(row.status, 'completed');
    assert.deepEqual(toasts, []);
    for(const key of ['session_id','origin_session_id','run_id','stream_message_id','message_id','native_identity']){
      assert.equal(row[key], canonical[key], key);
      assert.equal(record[key], canonical[key], key);
    }
    assert.equal(record.terminal, 'completed');
    assert.equal(record.blocks[0].status, 'complete');
    assert.equal(record.blocks[0].core_confirmed, true);
    assert.equal(record.blocks[0].render_ready, true);
    assert.match(record.blocks[0].html, /<iframe/);
    assert.match(record.blocks[0].html, /sandbox="allow-scripts"/);
  });
  assert.equal((await http('/d/counts')).turn, 0);
});
