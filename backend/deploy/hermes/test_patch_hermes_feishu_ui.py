"""Offline installation on the exact c07501ec snapshot, never on runtime files."""
import importlib
import ast
import hashlib
import os
import shutil
from pathlib import Path
import subprocess
import tempfile
import tarfile
import unittest
from unittest.mock import patch

UPSTREAM=Path(os.environ.get('HERMES_UI_SOURCE_ROOT',str(Path.home()/'.hermes/hermes-agent'))).expanduser()
COMMIT='c07501ec411b5364e5b12b7258c25a6a4c758545'
FILES=('gateway/platforms/base.py','plugins/platforms/feishu/adapter.py','gateway/run_turn.py','gateway/run_shutdown.py')


def audited_source():
    value=os.environ.get('HERMES_UI_AUDITED_SOURCE_ROOT')
    if not value or not all((Path(value)/rel).is_file() for rel in (*FILES,'pyproject.toml')):
        raise unittest.SkipTest('actual audited VPS source copy required; set HERMES_UI_AUDITED_SOURCE_ROOT')
    return Path(value)


def require_source(root):
    try:
        result=subprocess.run(['git','-C',str(root),'cat-file','-e',COMMIT+'^{commit}'],capture_output=True)
    except OSError as exc:
        raise unittest.SkipTest(f'exact Hermes Git object {COMMIT} unavailable at {root}: {exc}') from exc
    if result.returncode:
        raise unittest.SkipTest(f'exact Hermes Git object {COMMIT} unavailable at {root}; set HERMES_UI_SOURCE_ROOT')


def installed_python(root):
    return Path(os.environ.get('HERMES_UI_PYTHON',str(root/'venv/bin/python'))).expanduser()


class PortableSourceTests(unittest.TestCase):
    def test_only_empty_type_params_are_ignored_across_python_versions(self):
        p=importlib.import_module('patch_hermes_feishu_ui')
        def method():return ast.parse('def f():\n    def nested(): pass\n').body[0]
        baseline=method()
        for node in ast.walk(baseline):
            if 'type_params' in node._fields:node._fields=tuple(f for f in node._fields if f!='type_params')
        expected=hashlib.sha256(ast.dump(baseline,include_attributes=False).encode()).hexdigest()
        newer=method()
        for node in ast.walk(newer):
            if isinstance(node,ast.FunctionDef):
                if 'type_params' not in node._fields:node._fields+=('type_params',)
                node.type_params=[]
        self.assertEqual(p.boundary_digest(newer),expected)
        newer.type_params=[ast.Name(id='SyntheticTypeParameter',ctx=ast.Load())]
        self.assertNotEqual(p.boundary_digest(newer),expected)
        newer=method();newer._fields+=('unknown_future_field',);newer.unknown_future_field=[]
        self.assertNotEqual(p.boundary_digest(newer),expected)

    def test_missing_exact_source_is_explicit_skip_and_interpreter_is_configurable(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(unittest.SkipTest,COMMIT):require_source(Path(temp))
            with patch.dict(os.environ,{'HERMES_UI_PYTHON':'/synthetic/python'}):
                self.assertEqual(installed_python(Path(temp)),Path('/synthetic/python'))


class PatchTests(unittest.TestCase):
    def setUp(self):
        require_source(UPSTREAM)
        self.assertIsNotNone(importlib.util.find_spec('patch_hermes_feishu_ui'),'U4 patcher missing')
        self.p=importlib.import_module('patch_hermes_feishu_ui')
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve()
        # The source of this fixture is a real, explicitly pinned Git object.
        for rel in (*FILES,'pyproject.toml'):
            data=subprocess.check_output(['git','-C',str(UPSTREAM),'show',COMMIT+':'+rel])
            path=self.root/rel;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
        (self.root/'.hermes-source-commit').write_text(COMMIT+'\n')

    def snapshot(self):return {str(p.relative_to(self.root)):p.read_bytes() for p in self.root.rglob('*') if p.is_file()}

    def test_cards_deploy_snapshot_restores_all_owned_code(self):
        before=self.snapshot()
        backup=self.root.parent/(self.root.name+'-cards-backup')
        self.addCleanup(shutil.rmtree,backup,True)
        self.p.backup_snapshot(self.root,backup)
        self.assertEqual(self.p.main([str(self.root)]),0)
        self.assertEqual(self.p.main([str(self.root),'--verify-installed']),0)
        self.p.restore_snapshot(self.root,backup)
        self.assertEqual(before,self.snapshot())

    def test_cards_contracts_are_packaged_from_canonical_source(self):
        changes=self.p.plan(self.root)
        self.assertIn('assisthub_feishu_ui/capability_contracts/models.py',changes)
        self.assertIn('assisthub_feishu_ui/moodle_contract.py',changes)
        self.assertIn('from .capability_contracts import',changes['assisthub_feishu_ui/feishu_evidence_views.py'])


    def test_check_is_read_only_install_compiles_and_second_install_is_identical(self):
        before=self.snapshot();self.assertEqual(self.p.main([str(self.root),'--check']),0)
        self.assertEqual(before,self.snapshot())
        self.assertEqual(self.p.main([str(self.root)]),0);after=self.snapshot()
        for rel in FILES:compile((self.root/rel).read_text(),rel,'exec')
        self.assertEqual(self.p.main([str(self.root)]),0);self.assertEqual(after,self.snapshot())
        self.assertIn('native_gate_for_turn',(self.root/'gateway/run_turn.py').read_text())

    def test_version_or_glue_anchor_drift_refuses_before_any_write(self):
        (self.root/'.hermes-source-commit').write_text('different')
        before=self.snapshot();self.assertEqual(self.p.main([str(self.root)]),1);self.assertEqual(before,self.snapshot())
        (self.root/'.hermes-source-commit').write_text(COMMIT)
        path=self.root/'gateway/platforms/base.py'
        path.write_text(path.read_text().replace('async def send_final_ledgered(','async def missing_final(',1))
        before=self.snapshot();self.assertEqual(self.p.main([str(self.root)]),1);self.assertEqual(before,self.snapshot())

    def test_preflight_compile_failure_leaves_all_files_unchanged(self):
        path=self.root/'gateway/run_shutdown.py';path.write_text(path.read_text()+'\n!invalid\n')
        before=self.snapshot();self.assertEqual(self.p.main([str(self.root)]),1);self.assertEqual(before,self.snapshot())

    def test_write_exception_restores_all_original_files(self):
        before=self.snapshot();original=self.p._write;calls=[]
        def failure(path,data):
            calls.append(path)
            if len(calls)==3:raise OSError('synthetic interrupted write')
            return original(path,data)
        with patch.object(self.p,'_write',failure):self.assertEqual(self.p.main([str(self.root)]),1)
        self.assertEqual(before,self.snapshot())

    def test_process_interrupt_requires_explicit_recovery_check_never_repairs(self):
        before=self.snapshot();original=self.p._write;calls=[]
        def killed(path,data):
            calls.append(path)
            if len(calls)==3:raise KeyboardInterrupt('synthetic process death')
            return original(path,data)
        with patch.object(self.p,'_write',killed):
            with self.assertRaises(KeyboardInterrupt):self.p.main([str(self.root)])
        interrupted=self.snapshot();self.assertNotEqual(before,interrupted)
        self.assertEqual(self.p.main([str(self.root),'--check']),1);self.assertEqual(interrupted,self.snapshot())
        self.assertEqual(self.p.main([str(self.root),'--recover']),0);self.assertEqual(before,self.snapshot())

    def test_recovery_refuses_to_overwrite_external_edit(self):
        original=self.p._write;calls=[]
        def killed(path,data):
            calls.append(path)
            if len(calls)==2:raise KeyboardInterrupt()
            return original(path,data)
        with patch.object(self.p,'_write',killed):
            with self.assertRaises(KeyboardInterrupt):self.p.main([str(self.root)])
        calls[0].write_bytes(b'# external unique edit\n')
        before=self.snapshot();self.assertEqual(self.p.main([str(self.root),'--recover']),1);self.assertEqual(before,self.snapshot())

    def test_old_task_patch_then_ui_and_ui_then_old_are_order_compatible(self):
        old=importlib.import_module('patch_hermes_feishu_task_cards')
        for rel,data in old.plan(self.root).items():old._write(self.root/rel,data)
        self.assertEqual(self.p.main([str(self.root)]),0)
        after=self.snapshot()
        self.assertFalse(old.plan(self.root),'old patch must not overwrite the UI helper')
        self.assertEqual(after,self.snapshot())

class AuditedPatchTests(PatchTests):
    """Actual private VPS code copy, never a manufactured commit marker."""
    def setUp(self):
        source=audited_source()
        self.p=importlib.import_module('patch_hermes_feishu_ui')
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve()
        for rel in (*FILES,'pyproject.toml'):
            path=self.root/rel;path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes((source/rel).read_bytes())

    def test_audited_snapshot_keeps_diagnostic_bytes_and_has_no_fabricated_marker(self):
        path=self.root/'gateway/run_turn.py';before=path.read_text()
        start=before.index('        try:  # assisthub-cards-diag')
        end=before.index('        return self._RunAgentDisplay(',start)
        diagnostic=before[start:end]
        self.assertEqual(self.p.main([str(self.root),'--check']),0)
        self.assertEqual(path.read_text(),before)
        self.assertEqual(self.p.main([str(self.root)]),0)
        self.assertIn(diagnostic,path.read_text())
        self.assertFalse((self.root/'.hermes-source-commit').exists())
        self.assertEqual(self.p.main([str(self.root),'--check']),0)
        self.assertFalse(self.p.plan(self.root))

    def test_every_whole_file_and_unapproved_diagnostic_variant_refuse(self):
        for rel in (*FILES,'pyproject.toml'):
            with self.subTest(rel=rel):
                path=self.root/rel;original=path.read_bytes()
                path.write_bytes(original+b'\n# synthetic unrelated drift\n')
                before=self.snapshot()
                self.assertEqual(self.p.main([str(self.root)]),1)
                self.assertEqual(before,self.snapshot());path.write_bytes(original)
        path=self.root/'gateway/run_turn.py';original=path.read_text()
        path.write_text(original.replace('enabled_call=%s','enabled_call=%r'))
        before=self.snapshot();self.assertEqual(self.p.main([str(self.root)]),1)
        self.assertEqual(before,self.snapshot());path.write_text(original)
        # Even the ordinary c075 method is NOT this audited snapshot's full file.
        start=original.index('        try:  # assisthub-cards-diag')
        end=original.index('        return self._RunAgentDisplay(',start)
        path.write_text(original[:start]+original[end:])
        before=self.snapshot();self.assertEqual(self.p.main([str(self.root)]),1)
        self.assertEqual(before,self.snapshot())


@unittest.skipUnless(os.environ.get('HERMES_UI_SDK_PATH'),'isolated SDK path required for installed-entrypoint smoke')
class InstalledNativeTests(unittest.TestCase):
    def copy_source(self,root):
        require_source(UPSTREAM)
        archive=root.parent/'source.tar'
        with archive.open('wb') as output:subprocess.run(['git','-C',str(UPSTREAM),'archive',COMMIT],stdout=output,check=True)
        with tarfile.open(archive) as bundle:bundle.extractall(root)
        (root/'.hermes-source-commit').write_text(COMMIT)

    def test_actual_installed_entrypoints_with_fake_network_and_intelligence(self):
        interpreter=installed_python(UPSTREAM)
        if not interpreter.is_file():
            self.skipTest(f'installed-entrypoint interpreter unavailable at {interpreter}; set HERMES_UI_PYTHON')
        p=importlib.import_module('patch_hermes_feishu_ui')
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve()/'source';root.mkdir()
            self.copy_source(root)
            self.assertEqual(p.main([str(root)]),0)
            script=root.parent/'native-e2e.py';script.write_text(NATIVE_E2E)
            home=root.parent/'home';home.mkdir()
            env=dict(PATH=os.environ.get('PATH','/usr/bin:/bin'),PYTHONPATH=str(root)+os.pathsep+os.environ['HERMES_UI_SDK_PATH'],HERMES_HOME=str(home),PYTHONDONTWRITEBYTECODE='1',HERMES_FEISHU_UI_MODE='test',HERMES_FEISHU_UI_TEST_CHAT_IDS='synthetic-chat')
            completed=subprocess.run([str(interpreter),str(script)],cwd=root,env=env,capture_output=True,text=True,timeout=60)
            self.assertEqual(completed.returncode,0,completed.stdout+completed.stderr)
            self.assertIn('INSTALLED_NATIVE_FAKE_E2E_PASS',completed.stdout)


class AuditedInstalledNativeTests(InstalledNativeTests):
    def copy_source(self,root):
        # This directory contains only captured remote code, not runtime home/config.
        source=audited_source()
        for path in source.rglob('*'):
            if path.is_file() and (path.suffix=='.py' or path.name=='pyproject.toml'):
                self.assertFalse(path.is_symlink())
                target=root/path.relative_to(source);target.parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(path,target)


NATIVE_E2E=r'''
import asyncio,json,os,socket,weakref
from pathlib import Path
from types import SimpleNamespace as NS
from contextlib import nullcontext
def deny(*a,**kw):raise AssertionError('network forbidden in offline smoke')
socket.socket.connect=deny;socket.create_connection=deny
from gateway.config import GatewayConfig,PlatformConfig,Platform
from gateway.session import SessionStore
from gateway.session_identity import RoutingIdentity
from gateway.platforms.base import MessageEvent,MessageType
from gateway.run_turn import GatewayTurnMixin
from gateway.run_turn_runner import TurnRunner
from plugins.platforms.feishu import adapter as adapter_module
from assisthub_feishu_ui import feishu_ui_delivery as ui
assert str(Path(adapter_module.__file__).resolve()).startswith(str(Path.cwd()))
assert adapter_module._load_lark_oapi(),'isolated SDK import missing'
home=Path(os.environ['HERMES_HOME'])
config=GatewayConfig()
store=SessionStore(home/'sessions',config)
adapter=adapter_module.FeishuAdapter(PlatformConfig(enabled=True,extra={'app_id':'synthetic-app','app_secret':'synthetic-offline-only'}))
adapter._owner_profile=None
created=[];patched=[];cards={};handled=[]
def response(mid):return NS(success=lambda:True,data=NS(message_id=mid))
def create(request):
    body=request.request_body;mid='synthetic-message-'+str(len(created)+1)
    created.append((body.msg_type,body.content,body.uuid,request.uri,request.paths.get('message_id')))
    if body.msg_type=='interactive':cards[mid]=json.loads(body.content)
    return response(mid)
def edit(request):
    mid=request.message_id;cards[mid]=json.loads(request.request_body.content);patched.append(mid);return response(mid)
def get(request):
    # Actual GetMessage returns a lossy projection, not the schema-2 send payload.
    assert request.message_id in cards
    return NS(success=lambda:True,data=NS(items=[NS(body=NS(content=json.dumps({'elements':[{'tag':'text','text':'synthetic projection'}],'title':'synthetic title'})))]))
adapter._client=NS(im=NS(v1=NS(message=NS(create=create,reply=create,patch=edit,get=get))))
async def blocking(method,request):return method(request)
adapter._run_blocking=blocking
class Runner(GatewayTurnMixin):
    session_store=store
    config=config
    def _profile_scope_for_source(self,source):return nullcontext()
    def _profile_name_for_source(self,*a,**kw):return None
    def _delivery_adapter_for(self,source):return adapter
    async def _run_agent_inner(self,message,context_prompt,history,source,session_id,**kw):
        assert ui.CURRENT.get() is not None,'real _run_agent failed to bind presentation context'
        assert ui.REQUEST_GUIDANCE in context_prompt
        ui.ensure_tool_registered()
        from toolsets import resolve_toolset
        assert 'present_result' in resolve_toolset('assisthub-ui')
        await adapter.send_native_task_card_progress(source.chat_id,[{'id':'1','title':'web_search - synthetic search','status':'in_progress'}])
        await adapter.send_native_task_card_progress(source.chat_id,[{'id':'1','title':'web_search - synthetic search','status':'complete'}])
        await native_cleanup(source)
        assert len(created)==1 and len(patched)==2,'existing progress cleanup must only patch'
        await adapter.send_native_task_card_progress(source.chat_id,[{'id':'late-cleanup','title':'web_search - late','status':'complete'}])
        assert len(created)==1 and len(patched)==2,'late progress after cleanup must stay closed'
        result=await asyncio.to_thread(ui.present_result,{'conclusion':'合成完成','groups':[],'question':'接着查吗？','buttons':[{'id':'go','label':'接着查','kind':'primary'}]})
        assert json.loads(result)['status']=='staged'
        return {'final_response':'tail which must not be sent'}
runner=Runner();adapter.gateway_runner=runner
async def native_cleanup(source):
    # Exact c075 TurnRunner finally block and its actual reply_to/metadata call.
    ctx=NS(_run_still_current=lambda:False,source=source,_progress_reply_to=source.message_id,_progress_metadata={})
    await TurnRunner(runner,ctx)._send_native_task_card_progress(adapter)
native_build=adapter.build_source
def build(**kw):
    source=native_build(**kw)
    # Fake host routing registry; use the real frozen native identity object.
    source._identity=RoutingIdentity('default','default',home,home,multiplexed=False,transport=weakref.ref(adapter))
    return source
adapter.build_source=build
source=build(chat_id='synthetic-chat',chat_type='group',user_id='synthetic-user',message_id='synthetic-root')
entry=store.get_or_create_session(source)
async def sender(identity):return {'user_id':identity.open_id,'user_name':'synthetic user','user_id_alt':''}
adapter._resolve_sender_profile=sender
async def handle(incoming):
    assert incoming.message_type is MessageType.TEXT and incoming.text=='接着查'
    b=ui.bind_turn(adapter,incoming.source,entry.session_id,incoming.message_id,'synthetic-root')
    incoming._assisthub_ui=b
    incoming._gateway_active_turn_session_key=entry.session_key
    incoming._gateway_active_turn_token=store.mark_turn_active(entry.session_key)
    prepared=runner._PreparedTurn([], '',incoming.text,incoming.text,None,None,entry.session_id,'native-input-'+incoming.message_id)
    ui.native_gate_for_turn(runner,incoming,prepared)
    assert store.has_input_owner(entry.session_id,prepared.persistence_owner)
    handled.append(incoming.message_id)
adapter.handle_message=handle
async def typing(*a,**kw):return None
adapter.send_typing=typing;adapter.stop_typing=typing
async def main():
    adapter._loop=asyncio.get_running_loop()
    for index,tasks in enumerate((None,[],[{'id':'present','title':'present_result - synthetic','status':'complete'}],[{'id':'present','tool_name':'present_result','status':'complete'}])):
        eid='synthetic-no-tools-'+str(index)
        no_tools=MessageEvent(text='synthetic plain input',message_type=MessageType.TEXT,source=source,message_id=eid)
        bound=ui.bind_turn(adapter,source,entry.session_id,eid,eid);no_tools._assisthub_ui=bound
        token=ui.CURRENT.set(bound)
        try:
            if tasks is not None:await adapter.send_native_task_card_progress(source.chat_id,tasks)
            await native_cleanup(source)
            await adapter.send_native_task_card_progress(source.chat_id,[{'id':'late-empty-cleanup','title':'web_search','status':'complete'}])
        finally:ui.CURRENT.reset(token)
        assert not created and not patched,('empty/native presentation cleanup created progress',tasks,created,patched)
        plain,_=await adapter.send_final_ledgered(no_tools,entry.session_key,'合成普通结果。',{},reply_to=eid)
        assert plain.success and len(created)==1 and created[0][4]==eid
        assert not bound.store.peek_delivery(bound.turn,'progress')
        created.clear();patched.clear();cards.clear()
    event=MessageEvent(text='synthetic input',message_type=MessageType.TEXT,source=source,message_id='synthetic-root')
    b=ui.bind_turn(adapter,source,entry.session_id,event.message_id,'synthetic-root');assert b
    event._assisthub_ui=b
    await runner._run_agent(event.text,'native-context',[],source,entry.session_id,inbound_message_id=event.message_id,event_message_id='synthetic-root',session_key=entry.session_key)
    result,owner=await adapter.send_final_ledgered(event,entry.session_key,'tail which must not be sent',{},reply_to='synthetic-root')
    assert result.success and owner is adapter
    assert len(created)==2 and len(patched)==2,(created,patched)
    assert created[0][3].endswith('/:message_id/reply') and created[0][4]=='synthetic-root' and created[1][3].endswith('/messages') and created[1][4] is None
    assert 'tail which' not in created[1][1]
    await adapter.send_final_ledgered(event,entry.session_key,'different tail',{},reply_to='synthetic-root')
    assert len(created)==2
    # Late progress carries its original request context, as native queue tasks do.
    token=ui.CURRENT.set(b)
    try:await adapter.send_native_task_card_progress(source.chat_id,[{'id':'late-ui','title':'web_search - late','status':'in_progress'}])
    finally:ui.CURRENT.reset(token)
    cid=ui.digest([ui.NAMESPACE,ui.asdict(b.turn)])[:32]
    import copy
    original=copy.deepcopy(cards[result.message_id])
    # Discard process memory, reopen the durable store, then use the real SDK callback.
    adapter.__dict__.pop('_assisthub_ui_turns',None)
    from dataclasses import replace
    b=replace(b,store=ui.UiStore(b.store.path))
    from lark_oapi.event.callback.model.p2_card_action_trigger import P2CardActionTrigger
    click=P2CardActionTrigger({'header':{'app_id':'synthetic-app'},'event':{'operator':{'open_id':'synthetic-user'},'context':{'open_chat_id':'synthetic-chat','open_message_id':result.message_id},'action':{'value':{'namespace':ui.NAMESPACE,'card_id':cid,'revision':1,'button_id':'go'}}}})
    reply=await asyncio.to_thread(adapter._on_card_action_trigger,click)
    assert reply.toast.content=='已接纳'
    await asyncio.sleep(.05)
    again=await asyncio.to_thread(adapter._on_card_action_trigger,click)
    assert again.toast.content=='已经选过了'
    await asyncio.sleep(.05)
    assert len(handled)==1,handled
    assert b.store.event_status(handled[0])=='native_admitted'
    assert b.store.claim(handled[0]) is None
    assert b.store.card(cid)['state']=='selected'
    assert result.message_id in patched
    restored=cards[result.message_id]
    assert restored['config']==original['config'] and restored['body']['elements'][:-2]==original['body']['elements'][:-1]
    assert 'done_outlined' in json.dumps(restored)
    assert restored['body']['elements'][-1]['text']['content'].startswith('已选择 · ')
    selected_button=restored['body']['elements'][-2]['elements'][0]
    assert selected_button['background_style']=='cus-btn'
    assert selected_button['elements'][0]['text']['text_color']=='cus-btn-text'
    assert len(created)==2,'choice restore/duplicate created another message'
    # Ordinary-text close also restores the full original wire after memory loss.
    from assisthub_feishu_ui.feishu_result_cards import validate_result
    closed=replace(b,turn=replace(b.turn,turn='synthetic-text-close'))
    ui._memory(closed)['view']=validate_result({'conclusion':'合成完整结果','groups':[],'question':'接着查吗？','buttons':[{'id':'go','label':'接着查','kind':'primary'}]})
    closed_result=await ui.final_card(closed,'tail must not be sent')
    closed_id=ui.digest([ui.NAMESPACE,ui.asdict(closed.turn)])[:32]
    adapter.__dict__.pop('_assisthub_ui_turns',None)
    closed=replace(closed,store=ui.UiStore(closed.store.path))
    assert closed.store.text_replied(closed.turn)==[closed_id]
    assert await ui.update_choice(closed,closed_id) is not None
    assert '已在对话中回复' in json.dumps(cards[closed_result['message_id']],ensure_ascii=False)
    disabled_button=cards[closed_result['message_id']]['body']['elements'][-2]['elements'][0]
    assert disabled_button['disabled'] is True and disabled_button['background_style']=='cus-group'
    assert disabled_button['elements'][0]['text']['text_color']=='default'
    before=len(created);edit_method=adapter._client.im.v1.message.patch
    adapter._client.im.v1.message.patch=lambda request:NS(success=lambda:False,code=230001)
    try:assert await ui.update_choice(closed,closed_id) is None
    finally:adapter._client.im.v1.message.patch=edit_method
    assert len(created)==before and len(handled)==1,'failed edit must never send/reprocess'
    # Pre-send snapshot I/O failure uses the existing native plain transport with all facts.
    broken=replace(b,turn=replace(b.turn,turn='synthetic-snapshot-io-failure'))
    ui._memory(broken)['view']=validate_result({'conclusion':'合成保全事实','groups':[{'id':'g','rows':[{'id':'r','title':'合成条目','subtitle':'合成细节','status_class':'todo','status_text':'待查','source_url':'https://example.org/synthetic'}]}],'buttons':[{'id':'go','label':'接着查','kind':'primary'}]})
    writer=broken.store.writer
    def no_snapshot(path,value):
        if path.parent.name.endswith('.cards'):raise OSError('synthetic snapshot write failure')
        return writer(path,value)
    broken.store.writer=no_snapshot
    try:plain=await ui.final_card(broken,'tail missing facts')
    finally:broken.store.writer=writer
    assert plain['status']=='delivered' and created[-1][0] in ('text','post')
    sent_plain=json.dumps(json.loads(created[-1][1]),ensure_ascii=False)
    assert all(fact in sent_plain for fact in ['合成保全事实','合成条目','合成细节','待查','https://example.org/synthetic'])
    assert len(created)==before+1
    # Restart reconciliation uses the REAL native transcript store, not a bool fixture.
    from dataclasses import replace
    def queued(name):
        turn=replace(b.turn,turn='synthetic-'+name)
        cid=b.store.create_choice(turn,[{'id':'go','label':'接着查'}],message_id='synthetic-'+name,route={'session_key':entry.session_key,'thread_id':None,'chat_type':'group'})
        return b.store.accept(cid,1,'go',turn)['event_id'],cid
    missing,c_missing=queued('unaccepted')
    b.store.claim(missing,owner_pid=99999999);b.store.native_prepared(missing,entry.session_id,'owner-not-written')
    assert not store.has_input_owner(entry.session_id,'owner-not-written')
    await ui.recover_adapter(adapter)
    assert handled.count(missing)==1 and b.store.event_status(missing)=='native_admitted'
    committed,c_committed=queued('receipt-lost')
    b.store.claim(committed,owner_pid=99999999);b.store.native_prepared(committed,entry.session_id,'native-proof')
    store.append_to_transcript(entry.session_id,{'role':'user','content':'接着查','message_id':committed,'display_metadata':{'gateway_input_owner':'native-proof'}})
    assert store.has_input_owner(entry.session_id,'native-proof')
    await ui.recover_adapter(adapter)
    assert committed not in handled and b.store.event_status(committed)=='native_admitted'
    unknown,c_unknown=queued('query-unknown')
    b.store.claim(unknown,owner_pid=99999999);b.store.native_prepared(unknown,entry.session_id,'unreadable-owner')
    query=store.has_input_owner
    def unreadable(*a):raise OSError('synthetic native read failure')
    store.has_input_owner=unreadable
    try:await ui.recover_adapter(adapter)
    finally:store.has_input_owner=query
    assert unknown not in handled and b.store.event_status(unknown)=='unknown'
    assert b.store.card(c_unknown)['state']=='selected' and b.store.claim(unknown) is None
    print('INSTALLED_NATIVE_FAKE_E2E_PASS: exact installed run_agent/progress/final/callback; native transcript receipt; no HTTP')
asyncio.run(main())
'''

if __name__=='__main__':unittest.main()


class EvidenceModulePatchTests(unittest.TestCase):
    setUp=PatchTests.setUp

    def test_evidence_module_copied_and_result_import_rewritten(self):
        changes=self.p.plan(self.root)
        rel='assisthub_feishu_ui/feishu_evidence_views.py'
        self.assertIn(rel,changes)
        self.assertIn('from .feishu_result_cards import',changes[rel])
        self.assertNotIn('from feishu_result_cards import',changes[rel])
        compile(changes[rel],rel,'exec')
