"""Focused ownership checks for managed children and interactive API calls."""
import contextvars
from types import SimpleNamespace
import pytest
from deploy.hermes import patch_hermes_approval as approval


def test_nested_effect_is_same_execution_but_later_replay_is_denied():
    class Bridge:
        effect = approval.NativeRunApprovalBridge.effect
    call = {'native':True, 'bridge':Bridge(), 'effect_started':False, 'approval_ids':[]}
    token = approval._native_call.set(call)
    effects=[]; inherited=[]
    def outer():
        inherited.append(contextvars.copy_context())
        return approval._native_guarded_effect(lambda: effects.append('once') or 'ok')
    try:
        assert approval._native_guarded_effect(outer) == 'ok'
        with pytest.raises(approval.ApprovalError, match='closure already claimed'):
            inherited[0].run(approval._native_guarded_effect, lambda: effects.append('late'))
        with pytest.raises(approval.ApprovalError, match='closure already claimed'):
            approval._native_guarded_effect(lambda: effects.append('replay'))
        assert effects == ['once']
    finally:
        approval._native_call.reset(token)


def test_child_scope_drops_inherited_claim_and_restores_parent():
    class Bridge:
        effect = approval.NativeRunApprovalBridge.effect
    call={'native':True, 'bridge':Bridge(), 'effect_started':True, 'approval_ids':[]}
    token=approval._native_call.set(call)
    try:
        child=contextvars.copy_context()
        # Reproduce the observed inherited closure error before the scope fix.
        with pytest.raises(approval.ApprovalError, match='closure already claimed'):
            child.run(approval._native_guarded_effect, lambda:'not-executed')
        def execute():
            with approval.managed_child_approval_scope():
                assert approval._native_call.get() is None
                return approval._native_guarded_effect(lambda:'actual-child-effect')
        assert child.run(execute)=='actual-child-effect'
        assert approval._native_call.get() is call
        with pytest.raises(approval.ApprovalError):approval._native_guarded_effect(lambda:'replay')
    finally:
        approval._native_call.reset(token)


def test_presence_requires_current_bound_owner_and_actual_waiter(monkeypatch):
    import sys
    from types import ModuleType
    session=SimpleNamespace(run_id='run',session_id='session')
    identity={'authenticated':True,'principal':'owner','profile':'default','allowed_sessions':['session']}
    bridge=SimpleNamespace(session_events={'run':object()},identity_for_run=lambda run:identity,
        authority=SimpleNamespace(_identity=lambda facts,sid: (facts['principal'],facts['profile']) if sid in facts['allowed_sessions'] else (_ for _ in ()).throw(PermissionError())))
    fake=SimpleNamespace(_presence=lambda *a,**k:(None,False,False,False),
        _unattended_contexts=lambda:[SimpleNamespace(name='unattended')],
        get_current_session_key=lambda:'run',_gateway_notify_cb=lambda run:object())
    ctx=SimpleNamespace(_is_cron_approval_context=lambda:False,_is_single_query_approval_context=lambda:False)
    binding=SimpleNamespace(validate=lambda:None)
    module=ModuleType('ui26_native_turn'); module._CURRENT=contextvars.ContextVar('current',default=binding)
    monkeypatch.setitem(sys.modules,'ui26_native_turn',module)
    approval._install_session_presence(fake,ctx)
    call={'native':True,'bridge':bridge,'run':session,'effect_started':False}
    token=approval._native_call.set(call)
    try:
        assert fake._presence()[2] is True and fake._unattended_contexts()==[]
        bridge.session_events.clear()
        assert fake._presence()[2] is False and len(fake._unattended_contexts())==1
    finally:approval._native_call.reset(token)
