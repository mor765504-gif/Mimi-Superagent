"""Native dispatcher rejects stale and mismatched authority before a native turn."""
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from adapters.capability_contracts.ui26_dispatch import DispatchRejected
from deploy.mimi_cli.mimi_registry_features import NativeRegistryDispatch

class NativeDispatchTest(unittest.TestCase):
    def test_fences_revalidate_identity_route_model_and_registry(self):
        with tempfile.TemporaryDirectory() as d:
            config=Path(d)/'config.yaml';config.write_text('model:\n  default: model-a\n  provider: test\n')
            state={'alive':True,'route_rev':1,'bot':'mimi','version':'v1','api':True}
            scope=('owner','default')
            def identity(_):
                return dict(authenticated=True,principal='owner',profile='default',allowed_seats=['mimi'],allowed_sessions=['sid']) if state['alive'] else None
            class Client:
                def open(self,*args):
                    if not state['api']:raise OSError('offline')
                    return {'data':[]}
            class Profiles:
                transport=lambda *a,**k:None
                clients={scope:{'default':Client()}}
                def bindings(self,auth):return {'bindings':{'mimi':'default'}}
                def call(self,auth,op,sid):return dict(bot_id=state['bot'],route_id='r',revision=state['route_rev'],authorization_generation=1,hermes_profile='default')
            app=SimpleNamespace(services={'ui26.identity_for':identity,'mimi_profiles':Profiles(),
                'target_role_adapter':SimpleNamespace(registry=lambda:{'version':state['version']})})
            dispatch=NativeRegistryDispatch(app=app,kernel=SimpleNamespace(runner=object(),adapter=object()),scope=scope,selector='x',model_config=config)
            registry={'version':'v1','seats':[{'id':'mimi','seat_id':'mimi','status':'active','role_id':'mimi'}]}
            def admit():return dispatch.admit(registry,dispatch.roles(),identity(None),'mimi','v1','sid','hello')
            receipt=admit();dispatch.fence(receipt)
            for key,value,code in [('alive',False,'AUTH_REQUIRED'),('bot','other','SESSION_BINDING_MISMATCH'),('route_rev',2,'SESSION_CHANGED'),('version','v2','SEAT_CHANGED'),('api',False,'ROLE_UNAVAILABLE')]:
                with self.subTest(key=key):
                    receipt=admit();old=state[key];state[key]=value
                    with self.assertRaises(DispatchRejected) as err:dispatch.fence(receipt)
                    self.assertEqual(err.exception.code,code);state[key]=old
            receipt=admit();config.write_text('model:\n  default: model-b\n  provider: test\n')
            with self.assertRaises(DispatchRejected) as err:dispatch.fence(receipt)
            self.assertEqual(err.exception.code,'ROLE_CHANGED')
            with self.assertRaises(DispatchRejected) as err:dispatch.admit(registry,dispatch.roles(),identity(None),'mimi','old','sid','hello')
            self.assertEqual(err.exception.code,'SEAT_CHANGED')
            state['api']=False;self.assertEqual(dispatch.roles(),[])

if __name__=='__main__':unittest.main()
