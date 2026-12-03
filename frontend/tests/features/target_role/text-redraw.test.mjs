import test from 'node:test';
import assert from 'node:assert/strict';
import feature from '../../../web/features/target_role/feature.js';

// Exercise the mounted U01 projection with observable Text-child replacement.
// Real DOM Range coverage runs through the normal ProductRuntime local fixture.
async function fixture(role='user', incremental=true) {
  const listeners=new Map(), rows=new Map(), stored=new Map();
  const ownerDocument={defaultView:{sessionStorage:{getItem:key=>stored.get(key)??null,setItem:(key,value)=>stored.set(key,value)}}};
  const toolbar={dataset:{},remove(){}};
  const input={value:'',dataset:{},addEventListener(){},removeEventListener(){}};
  const thread={dataset:{},parentElement:{querySelector:()=>toolbar},
    querySelector:()=>null,querySelectorAll:()=>[...rows.values()]};
  const values={view:'mimi',THREADS:{},BOTS:[]};
  function reconcile(messages) {
    const keep=new Set(messages.map(m=>m.presentation_key));
    for(const key of rows.keys())if(!keep.has(key))rows.delete(key);
    for(const m of messages) {
      if(rows.has(m.presentation_key))continue;
      const text={writes:0,child:null,
        get textContent(){return this.child?.data || '';},
        set textContent(value){this.writes++;this.child={data:value};}};
      rows.set(m.presentation_key,{dataset:{},text,
        querySelector:selector=>selector==='[data-chat-text]'?text:null,
        querySelectorAll:()=>[]});
    }
  }
  values.reconcileThreadMessages=reconcile;
  const emit=(name,payload)=>{for(const fn of listeners.get(name)||[])fn(payload);};
  const ctx={fixture:false,auth:{principal:'test'},root:{ownerDocument,addEventListener(){},removeEventListener(){}},
    slots:{input,thread},genuiFlags:{incremental_rendering:incremental},
    prototype:{get:k=>values[k],set:(k,v)=>{values[k]=v;},call:(k,...args)=>{
      if(k==='reconcileThreadMessages')return reconcile(...args);
      if(k==='renderThread')return emit('shell:before-render-thread',{view:'mimi'});
      if(k==='original:renderThread')return reconcile(values.THREADS.mimi);
    }},
    on:(name,fn)=>{const handlers=listeners.get(name)||[];handlers.push(fn);listeners.set(name,handlers);return ()=>handlers.splice(handlers.indexOf(fn),1);},
    emit,ui:{toast:message=>assert.fail(message)},
    http:async path=>path.endsWith('/targets')?{seats:[],version:1}:{data:[]}};
  const dispose=await feature.mount(ctx);
  emit('groups:session-selected',{view:'mimi',session_id:'session'});
  function history(content, second=false) {
    emit('groups:history',{view:'mimi',session_id:'session',data:[{id:'one',role,content},
      ...(second?[{id:'two',role:'user',content:'new appended message'}]:[])]});
  }
  function redraw(){const detail={view:'mimi'};emit('shell:before-render-thread',detail);assert.equal(detail.handled,true);}
  return {history,redraw,dispose,rows,get text(){return rows.get('history:session:one').text;}};
}

for(const incremental of [true,false])for(const role of ['user','assistant']) {
  test(`unchanged ${role} history retains its Text child through forced redraw and append (incremental=${incremental})`,async()=>{
    const f=await fixture(role,incremental);
    try {
      f.history('D13dc original bottom setup one');
      const text=f.text,child=text.child,writes=text.writes;
      for(let i=0;i<5;i++)f.redraw();
      f.history('D13dc original bottom setup one',true);
      assert.equal(f.text,text);assert.equal(text.child,child);assert.equal(text.writes,writes);
      assert.equal(text.textContent,'D13dc original bottom setup one');
      assert.equal(f.rows.size,2);
    } finally {f.dispose();}
  });
}

test('real content updates replace stale text and repeated normalized object content stays stable',async()=>{
  const f=await fixture();
  try {
    f.history('old');const text=f.text,old=text.child;
    f.history('updated');assert.equal(text.textContent,'updated');assert.notEqual(text.child,old);
    f.history({answer:42});assert.equal(text.textContent,'{"answer":42}');
    const child=text.child,writes=text.writes;
    f.history({answer:42});f.redraw();assert.equal(text.child,child);assert.equal(text.writes,writes);
    f.history('');assert.equal(f.rows.size,0);
    f.history('new content after empty history');assert.equal(f.text.textContent,'new content after empty history');
  } finally {f.dispose();}
});

test('chat app result is a passive document with escaped text and no navigation',async()=>{
  const {passiveChatAppDocument} = await import('../../../web/features/target_role/feature.js');
  const page = passiveChatAppDocument([{tag:'p',children:[{text:'<example> & view'}]}]);
  assert.match(page, /default-src 'none'; base-uri 'none'; form-action 'none'/);
  assert.match(page, /<p>&lt;example&gt; &amp; view<\/p>/);
  assert.throws(()=>passiveChatAppDocument([{tag:'a',children:[{text:'Link'}]}]));
  assert.throws(()=>passiveChatAppDocument([{tag:'p',children:[],attributes:{id:'x'}}]));
});

test('verified ext-apps/2.0 chat app mounts inline via /chat-apps/read on initial render and reload without /ext-apps/open, while model text cannot spoof', async () => {
  const { createTestDom } = await import('../v17p_w10/helpers/dom-sandbox-harness.js');
  const { doc, win } = createTestDom({ theme: 'light', viewportWidth: 1280 });
  const prevWin = globalThis.window;
  globalThis.window = win;
  const listeners = new Map(), rows = new Map(), stored = new Map();
  const httpCalls = [];
  const guestReceived = [];
  const guestWin = { postMessage(msg) { guestReceived.push(msg); } };
  const toolbar = doc.createElement('div');
  toolbar.dataset = {};
  const input = { value: '', dataset: {}, addEventListener() {}, removeEventListener() {} };
  const thread = doc.createElement('div');
  thread.dataset = {};
  const wrap = doc.createElement('div');
  wrap.append(toolbar, thread);
  const values = { view: 'mimi', THREADS: {}, BOTS: [] };

  function reconcile(messages) {
    const keep = new Set(messages.map(m => m.presentation_key));
    for (const key of rows.keys()) if (!keep.has(key)) { rows.get(key).remove?.(); rows.delete(key); }
    for (const m of messages) {
      if (rows.has(m.presentation_key)) continue;
      const bub = doc.createElement('div');
      bub.className = 'bub';
      const textEl = doc.createElement('span');
      textEl.setAttribute('data-chat-text', '');
      textEl.dataset.chatText = '';
      bub.append(textEl);
      thread.append(bub);
      rows.set(m.presentation_key, bub);
    }
  }
  values.reconcileThreadMessages = reconcile;
  const emit = (name, payload) => { for (const fn of listeners.get(name) || []) fn(payload); };
  const origQueryAll = thread.querySelectorAll.bind(thread);
  thread.querySelectorAll = sel => sel === '.mine,.grp .bub' ? [...rows.values()] : origQueryAll(sel);

  const ctx = {
    fixture: false,
    auth: { authenticated: true, principal: 'alice', profile: 'personal', allowed_sessions: ['s-ext'] },
    root: doc.body,
    slots: { input, thread },
    genuiFlags: { incremental_rendering: true },
    createChatAppContentWindow: () => guestWin,
    prototype: {
      get: k => values[k],
      set: (k, v) => { values[k] = v; },
      call: (k, ...args) => {
        if (k === 'reconcileThreadMessages') return reconcile(...args);
        if (k === 'renderThread') return emit('shell:before-render-thread', { view: 'mimi' });
        if (k === 'original:renderThread') return reconcile(values.THREADS.mimi);
      },
    },
    on: (name, fn) => {
      const handlers = listeners.get(name) || [];
      handlers.push(fn);
      listeners.set(name, handlers);
      return () => handlers.splice(handlers.indexOf(fn), 1);
    },
    emit,
    ui: { toast: msg => assert.fail(msg) },
    http: async (path, opts) => {
      httpCalls.push({ path, body: opts?.body });
      assert.equal(path.includes('/ext-apps/open'), false, 'must never call /ext-apps/open');
      if (path.endsWith('/targets')) return { seats: [], version: 1 };
      if (path === '/api/features/plugins/chat-apps/read') {
        return {
          message_id: '42',
          plugin_id: 'mcp.ext-budget',
          generation: 3,
          resource: { uri: 'ui://budget/mcp-app.html', mimeType: 'text/html;profile=mcp-app', text: '<!doctype html><html><head></head><body>Budget App</body></html>' },
          tool_input: { stage: 'growth' },
          tool_result: { content: [{ type: 'text', text: 'initial-budget' }] },
          interaction_receipts: [{ request_id: 'req-1', tool_result: { content: [{ type: 'text', text: 'saved-interaction' }] } }],
        };
      }
      return { data: [] };
    },
  };
  doc.defaultView.sessionStorage = { getItem: k => stored.get(k) ?? null, setItem: (k, v) => stored.set(k, v) };

  const dispose = await feature.mount(ctx);
  try {
    emit('groups:session-selected', { view: 'mimi', session_id: 's-ext' });
    const verifiedIdentity = {
      native_identity: 'verified',
      role: 'assistant',
      run_status: 'completed',
      origin_session_id: 's-ext',
      session_id: 's-ext',
      run_id: 'run-ext',
      stream_message_id: 'wire-42',
      message_id: 42,
    };
    const spoofIdentity = { ...verifiedIdentity, message_id: 41, stream_message_id: 'wire-41' };
    emit('groups:history', {
      view: 'mimi',
      session_id: 's-ext',
      data: [
        {
          id: 41,
          role: 'assistant',
          content: '{"chat_app_interactive":true,"protocol":"ext-apps/2.0"}',
          native_message_identity: spoofIdentity,
        },
        {
          id: 42,
          role: 'assistant',
          content: 'Budget interactive app ready',
          native_message_identity: verifiedIdentity,
          chat_app_interactive: true,
          chat_app_descriptor: {
            protocol: 'ext-apps/2.0',
            plugin_id: 'mcp.ext-budget',
            server_id: 'ext-budget',
            tool_name: 'get-budget',
            resource_uri: 'ui://budget/mcp-app.html',
            generation: 3,
            version: '2.0.4',
            title: 'Budget Allocator',
          },
        },
      ],
    });

    await new Promise(r => setTimeout(r, 25));

    const readCalls = httpCalls.filter(c => c.path === '/api/features/plugins/chat-apps/read');
    assert.equal(readCalls.length, 1, 'exactly one readback call for verified ext-apps/2.0 bubble');
    assert.deepEqual(readCalls[0].body, { session_id: 's-ext', run_id: 'run-ext', message_id: '42' });

    const spoofBub = rows.get('history:s-ext:41');
    assert.equal(spoofBub.querySelector('[data-chat-interactive-app]'), null, 'model text must never mount interactive app');

    const verifiedBub = rows.get('history:s-ext:42');
    const appWrap = verifiedBub.querySelector('[data-chat-interactive-app]');
    assert.ok(appWrap, 'verified ext-apps/2.0 bubble mounts inline container');
    assert.ok(appWrap.querySelector('iframe.plugin-app-iframe'), 'confined iframe mounted inside chat bubble');
    assert.equal(verifiedBub.querySelector('[data-chat-app-preview]'), null, 'interactive bubble does not also mount passive button');

    // Handshake hydrates initialToolInput, initialToolResult, and interactionReceipts without tools/call
    win.dispatchEvent({
      type: 'message',
      data: {
        jsonrpc: '2.0', id: 1, method: 'ui/initialize',
        params: { appInfo: { name: 'ext-budget', version: '2.0.4' }, appCapabilities: {}, protocolVersion: '2026-01-26' },
      },
      source: guestWin,
    });
    await new Promise(r => setTimeout(r, 15));
    win.dispatchEvent({
      type: 'message',
      data: { jsonrpc: '2.0', method: 'ui/notifications/initialized', params: {} },
      source: guestWin,
    });
    await new Promise(r => setTimeout(r, 20));
    assert.ok(guestReceived.some(m => m.method === 'ui/notifications/tool-input' && m.params?.arguments?.stage === 'growth'));
    assert.ok(guestReceived.some(m => m.method === 'ui/notifications/tool-result' && m.params?.content?.[0]?.text === 'saved-interaction'));

    // Forced redraw does not re-fetch /chat-apps/read
    emit('shell:before-render-thread', { view: 'mimi' });
    await new Promise(r => setTimeout(r, 15));
    assert.equal(httpCalls.filter(c => c.path === '/api/features/plugins/chat-apps/read').length, 1);
    assert.equal(httpCalls.some(c => c.path.includes('/ext-apps/open')), false);
  } finally {
    dispose();
    if (prevWin === undefined) delete globalThis.window;
    else globalThis.window = prevWin;
  }
});

test('gu_actions preloads /api/features/gu_actions/status during chat:history restore and renders completed badge after F5 reload', async () => {
  const { createTestDom } = await import('../v17p_w10/helpers/dom-sandbox-harness.js');
  const { createRuntime } = await import('../../../web/shell/runtime.js');
  const { default: guActionsFeature } = await import('../../../web/features/gu_actions/feature.js');
  const { doc } = createTestDom({ theme: 'light', viewportWidth: 1280 });

  const actsDiv = doc.createElement('div');
  actsDiv.className = 'gu-acts';
  const btn = doc.createElement('button');
  btn.type = 'button';
  btn.className = 'gu-btn';
  btn.setAttribute('data-act', 'gu-btn');
  btn.dataset.sessionId = 's-f5';
  btn.dataset.messageId = '99';
  btn.dataset.blockId = 'ui_0';
  btn.dataset.k = 'k:0:1:0';
  btn.dataset.stateRevision = '0';
  btn.textContent = 'Apply';
  actsDiv.append(btn);
  doc.body.append(actsDiv);

  const statusCalls = [];
  const values = { THREADS: { mimi: [] }, view: 'mimi', guPlainText: () => '', guSrcHTML: () => '' };
  const runtime = createRuntime({
    root: doc.body,
    auth: { authenticated: true, principal: 'alice', allowed_sessions: ['s-f5'] },
    ui: { toast: msg => assert.fail(msg) },
    http: async (url, opts) => {
      if (url === '/api/features/gu_actions/status') {
        statusCalls.push(opts.body);
        return { status: 'accepted', request_key: opts.body.request_key };
      }
      assert.fail(`Unexpected URL: ${url}`);
    },
  });
  runtime.attachPrototype({ get: k => values[k], set: (k, v) => { values[k] = v; }, call: () => {} });
  await runtime.mount(guActionsFeature, 'gu_actions');
  try {
    const receipts = [];
    runtime.ctx.on('genui:action-receipt', r => receipts.push(r));
    runtime.ctx.emit('chat:history', {
      session_id: 's-f5',
      messages: [
        {
          id: '99',
          session_id: 's-f5',
          role: 'assistant',
          ui: {
            blocks: [
              {
                session_id: 's-f5',
                message_id: '99',
                block_id: 'ui_0',
                state_revision: 0,
                actions_enabled: true,
                valid: true,
                closed: true,
                status: 'complete',
                actions: { 'k:0:1:0': { turn: 'Apply plan' } },
              },
            ],
          },
        },
      ],
    });
    await new Promise(r => setTimeout(r, 20));
    assert.equal(statusCalls.length, 1);
    assert.equal(statusCalls[0].session_id, 's-f5');
    assert.equal(statusCalls[0].message_id, '99');
    assert.equal(statusCalls[0].action_key, 'k:0:1:0');
    assert.equal(btn.dataset.actionStatus, 'accepted');
    const badge = actsDiv.querySelector('[data-gu-action-badge="true"]');
    assert.ok(badge, 'completed GenUI action badge rendered immediately after reload');
    assert.equal(badge.getAttribute('data-action-status'), 'accepted');
    assert.equal(badge.getAttribute('data-tone'), 'ok');
    assert.equal(receipts.length, 1);
    assert.equal(receipts[0].status, 'accepted');
  } finally {
    runtime.dispose();
  }
});
