"""Production-source regression for canonical profile propagation, no live accounts."""
import ast
import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HERE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('session_profile_patch',HERE/'patch_hermes_session_profile.py')
patcher=importlib.util.module_from_spec(spec);spec.loader.exec_module(patcher)

class CanonicalProfileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source=Path(os.environ['HERMES_SESSION_SOURCE_FILE']).read_text()
        tree=ast.parse(patcher.patched_source(cls.source))
        runner=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='GatewayRunner')
        method=next(n for n in runner.body if isinstance(n,ast.FunctionDef) and n.name=='_set_session_env')
        method.returns=None
        for arg in method.args.args:arg.annotation=None
        ns={};exec(compile(ast.fix_missing_locations(ast.Module(body=[method],type_ignores=[])),'native-session-env','exec'),ns)
        cls.bind=staticmethod(ns['_set_session_env'])

    def event(self,profile,*,raw=None,bound=True):
        from gateway.session_identity import resolve_identity
        from gateway.config import Platform
        source=SimpleNamespace(profile=raw,platform=Platform.FEISHU,chat_id='chat',chat_type='dm',
            user_id='owner',chat_name=None,thread_id=None,user_id_alt=None,user_name=None,message_id='event')
        if bound:
            runner=SimpleNamespace(config=SimpleNamespace(multiplex_profiles=False),
                _primary_profile_name=profile,_transport_owner=lambda source:None)
            resolve_identity(source,runner=runner)
        return SimpleNamespace(source=source,message_id='event',text='hello',media_urls=[],internal=False)

    def test_native_context_uses_canonical_default_and_school(self):
        from gateway import session_context
        for name in ('default','school'):
            with self.subTest(profile=name):
                event=self.event(name)
                tokens=self.bind(SimpleNamespace(adapters={}),SimpleNamespace(source=event.source,session_key='fixture'))
                try:self.assertEqual(session_context._VAR_MAP['HERMES_SESSION_PROFILE'].get(),name)
                finally:session_context.clear_session_vars(tokens)

    def test_unbound_source_does_not_gain_default_from_raw_or_environment(self):
        for raw in (None,'default','school'):
            event=self.event('default',raw=raw,bound=False)
            with patch.dict(os.environ,{'HERMES_SESSION_PROFILE':'default'}),self.assertRaisesRegex(ValueError,'canonical_session_identity_required'):
                self.bind(SimpleNamespace(adapters={}),SimpleNamespace(source=event.source,session_key='fixture'))

    def test_school_hook_accepts_bound_standalone_and_rejects_wrong_or_unbound(self):
        from deploy.hermes.plugins import school_ingress as plugin
        cfg={'SCHOOL_OWNER_ID':'owner','SCHOOL_CHAT_ID':'chat'}
        with patch.object(plugin,'binding',return_value=cfg):
            self.assertIsNone(plugin.pre_gateway_dispatch(event=self.event('school')))
            for e in (self.event('default',raw='school'),self.event('school',raw='school',bound=False)):
                self.assertEqual(plugin.pre_gateway_dispatch(event=e)['action'],'skip')
            e=self.event('school');e.source.user_id='other'
            self.assertEqual(plugin.pre_gateway_dispatch(event=e)['action'],'skip')
        plugin._events.clear();plugin._results.clear()

    def test_default_stop_identity_uses_bound_profile(self):
        from deploy.hermes.plugins import default_ingress as plugin
        self.assertEqual(plugin._native_identity(self.event('default'))['profile'],'default')
        self.assertEqual(plugin._native_identity(self.event('school',raw='default'))['profile'],'school')
        with self.assertRaisesRegex(ValueError,'canonical_identity_required'):
            plugin._native_identity(self.event('default',raw='default',bound=False))

    def test_patch_is_idempotent_and_rejects_drift(self):
        fixed=patcher.patched_source(self.source)
        self.assertEqual(patcher.patched_source(fixed),fixed)
        for source in (self.source.replace(patcher.OLD,'            profile="guessed",\n'),
                       fixed.replace(patcher.NEW,'            profile="guessed",\n')):
            with self.assertRaises(ValueError):patcher.patched_source(source)

if __name__=='__main__':unittest.main()
