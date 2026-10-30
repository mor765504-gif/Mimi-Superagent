import unittest
from server.app import App, Request
from server.shared.transport import ApiError

class BrowserRuntimeTest(unittest.TestCase):
    def test_unconfigured_and_admission(self):
        from server.features.browser_runtime.feature import register
        app=App();app.auth_provider=lambda r:dict(authenticated=True,principal='p',profile='q',allowed_sessions=['s'])
        register(app)
        status,value=app.handle(Request('POST','/api/features/browser_runtime/context',{}, {},{'session_id':'s'}))
        self.assertEqual((status,value),(200,{'version':'browser-ui/1','session_id':'s','availability':'unconfigured'}))
        with self.assertRaises(ApiError) as e:app.handle(Request('POST','/api/features/browser_runtime/open',{}, {},{'session_id':'s'}))
        self.assertEqual(e.exception.status,503)

    def make(self, service=None, auth=None):
        from server.features.browser_runtime.feature import register
        app=App(services={'browser_runtime':service} if service else {})
        app.auth_provider=lambda r:auth if auth is not None else dict(authenticated=True,principal='p',profile='q',allowed_sessions=['s'])
        register(app);return app
    def call(self,app,op,body,query=None):
        return app.handle(Request('POST','/api/features/browser_runtime/'+op,query or {},{},body))
    def test_admission_and_strict_requests(self):
        app=self.make()
        for op,body in [('context',{'session_id':'other'}),('open',{'session_id':'other'})]:
            with self.assertRaises(ApiError) as e:self.call(app,op,body)
            self.assertEqual(e.exception.status,403)
        for op,body in [('open',{'session_id':'s','actor':'agent'}),('input',{'handle':'h','generation':True,'kind':'key','key':'x'}),('input',{'handle':'h','generation':1,'kind':'click','x':True,'y':0}),('input',{'handle':'h','generation':1,'kind':'click','x':float('nan'),'y':0}),('input',{'handle':'h','generation':1,'kind':'key','key':'\0'}),('status',{'handle':'h','x':1})]:
            with self.subTest(op=op),self.assertRaises(ApiError) as e:self.call(app,op,body)
            self.assertEqual((e.exception.status,e.exception.code),(400,'BROWSER_BAD_REQUEST'))
        with self.assertRaises(ApiError) as e:self.call(self.make(auth={}), 'context',{'session_id':'s'})
        self.assertEqual(e.exception.status,401)
    def test_real_app_with_fake_port_and_error_redaction(self):
        class Port:
            def call(self,op,body,auth):
                self.args=(op,body,auth)
                if op=='context':return dict(version='browser-ui/1',session_id=body['session_id'],availability='available')
                return dict(version='browser-ui/1',handle='opaque',generation=1,control='agent',status='confirmed',viewport=dict(width=16,height=8))
        p=Port();app=self.make(p);self.assertEqual(self.call(app,'context',{'session_id':'s'})[1]['availability'],'available');self.assertEqual(self.call(app,'open',{'session_id':'s'})[1]['handle'],'opaque');self.assertEqual(p.args[2]['principal'],'p')
        class Fail:
            def call(self,*_):raise OSError('/secret/path selector token')
        with self.assertRaises(ApiError) as e:self.call(self.make(Fail()),'status',{'handle':'opaque'})
        self.assertEqual(e.exception.code,'BROWSER_UNAVAILABLE');self.assertNotIn('/secret',str(e.exception.payload()))
    def test_png_and_bad_service_envelopes(self):
        import base64,struct
        st=dict(version='browser-ui/1',handle='opaque',generation=1,control='self',status='confirmed',viewport=dict(width=16,height=8))
        raw=b'\x89PNG\r\n\x1a\n'+b'\0\0\0\rIHDR'+struct.pack('>II',16,8)
        class Port:
            def call(self,*_):return self.value
        p=Port();app=self.make(p);p.value={'state':st,'frame':dict(mime='image/png',data_base64=base64.b64encode(raw).decode(),width=16,height=8)}
        self.assertEqual(self.call(app,'frame',{'handle':'opaque','generation':1})[1],p.value)
        for bad in [dict(p.value,extra=1),{'state':st,'frame':dict(p.value['frame'],width=17)},{'state':st,'frame':dict(p.value['frame'],data_base64='!!!!')}]:
            p.value=bad
            with self.assertRaises(ApiError) as e:self.call(app,'frame',{'handle':'opaque','generation':1})
            self.assertEqual(e.exception.code,'BROWSER_UNKNOWN')
    def test_typed_denial_stale_expiry_and_unknown_are_opaque(self):
        class Failure(Exception):
            def __init__(self,status,code):self.status=status;self.code=code;super().__init__('/private/path token')
        class Port:
            def __init__(self,status,code):self.status=status;self.code=code
            def call(self,*_):raise Failure(self.status,self.code)
        for status,code in [(403,'BROWSER_DENIED'),(409,'BROWSER_STALE'),(410,'BROWSER_HANDLE_EXPIRED'),(503,'BROWSER_UNKNOWN')]:
            with self.subTest(code=code),self.assertRaises(ApiError) as e:self.call(self.make(Port(status,code)),'status',{'handle':'h'})
            self.assertEqual((e.exception.status,e.exception.code),(status,code));self.assertNotIn('/private',str(e.exception.payload()))
    def test_invalid_state_and_frame_fail_closed(self):
        class Port:
            def call(self,*_):return dict(version='browser-ui/1',handle='h',generation=True,control='agent',status='confirmed',viewport=dict(width=2,height=2))
        with self.assertRaises(ApiError) as e:self.call(self.make(Port()),'status',{'handle':'h'})
        self.assertEqual(e.exception.code,'BROWSER_UNKNOWN')
    def test_limits_and_protocol_scope(self):
        app=self.make()
        for payload in [dict(handle='h',generation=1,kind='click',x=10**400,y=0),dict(handle='h',generation=1,kind='key',key='a'*129),dict(handle='h',generation=1,kind='key',key='ok',profile_ref='secret')]:
            with self.subTest(payload=payload),self.assertRaises(ApiError) as e:self.call(app,'input',payload)
            self.assertEqual(e.exception.code,'BROWSER_BAD_REQUEST')
        with self.assertRaises(ApiError) as e:self.call(app,'context',{'session_id':'s'},query={'extra':['1']})
        self.assertEqual(e.exception.code,'BROWSER_BAD_REQUEST')
        from server.features.browser_runtime.feature import frame
        s=dict(version='browser-ui/1',handle='h',generation=1,control='self',status='confirmed',viewport=dict(width=1,height=1))
        self.assertFalse(frame(dict(state=s,frame=dict(mime='image/png',data_base64='A'*5592412,width=1,height=1))))
