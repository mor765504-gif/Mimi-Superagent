"""Actual App/Core assembly with synthetic native history; no external delivery."""
import importlib.util
import sys
from pathlib import Path
source=Path(__file__).resolve().parents[2]/'integration/ui26/isolated_host.py'
sys.path.insert(0,str(source.parent))
spec=importlib.util.spec_from_file_location('workspace_finish_base_fixture',source)
base=importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)
TEST_CONFIGURATION=True
_original=base.NativeProtocol.__init__
def setup(self,*args,**kwargs):
    _original(self,*args,**kwargs)
    self.messages['session-a']=[
      dict(id='fixture-user',session_id='session-a',role='user',content='请处理这个任务'),
      dict(id='fixture-tool-call',session_id='session-a',role='assistant',content=None,tool_calls=[dict(id='fixture-call',type='function',function=dict(name='workspace_search',arguments='{"query":"示例"}'))]),
      dict(id='fixture-tool-result',session_id='session-a',role='tool',tool_call_id='fixture-call',content='找到一条受控记录'),
      dict(id='fixture-empty',session_id='session-a',role='assistant',content=None),
      dict(id='fixture-final',session_id='session-a',role='assistant',content='这是基于受控记录的最终回复。'),
    ]
base.NativeProtocol.__init__=setup
build=base.build

# Explicit synthetic channel and binding. Real Core notification service,
# source validation, reservation, outbox and receipts; no delivery consumer.
_base_build=build
def build(core_host,root,state_root):
    from adapters.notify.ui26_notifications import NotificationService, NotificationSources, TrustedChannels, ReservedOutbox
    app,cleanup=_base_build(core_host,root,state_root)
    native=app.test_boundary['native']
    class SyntheticConnection:
        def read_binding(self,identity,kind,permission):
            if (identity['principal'],identity['profile'])!=base.SCOPE or kind!='wecom' or permission!='receive':
                raise PermissionError('fixture binding denied')
            return None,{'binding_target':'fixture-binding'}
    grants={base.SCOPE:{'fixture-channel':dict(label='隔离测试通道',to='chat:fixture-only',binding_target='fixture-binding')}}
    channels=TrustedChannels(SyntheticConnection(),grants)
    sources=NotificationSources(lambda path:dict(session_id='session-a',data=native.messages['session-a']),None)
    service=NotificationService(core_host.store,ReservedOutbox(Path(state_root)/'workspace-notifications',source='ui26'),sources,channels)
    class Adapter:
        def channels(self,identity):return {'channels':channels.list(identity)}
        def list(self,identity):return service.list(identity)
        def submit(self,identity,payload):return service.submit(identity,payload)
        def mark_read(self,identity,nid):return service.mark_read(identity,nid)
    app.services['notifications']=Adapter()
    return app,cleanup
