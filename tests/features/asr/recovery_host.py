"""Attempt2 loopback fault harness. Real app/U09/Core, synthetic provider/auth/draft.

Only this isolated harness exposes test controls. No production files are patched.
"""
import hashlib
import json
import base64
import io
import wave
from pathlib import Path
from isolated_host import IsolatedHost, ROOT, I0, U09


class RecoveryHost(IsolatedHost):
    def __init__(self):
        super().__init__(18400)
        self.mode = 'none'
        self.calls = []
        # Use the browser's registered WAV, not the setup fixture's audio.
        # Consent/provider remain explicit test fixtures.
        from adapters.capability_contracts import MaterialRef
        from adapters.multimodal.service import processing_binding
        original_context = self.test.context

        def context(identity, row):
            ctx = original_context(identity, row)
            def audio_profile(ref):
                raw = self.test.registry.resolve(ref).read_bytes()
                with wave.open(io.BytesIO(raw), 'rb') as wav:
                    return {'duration_s':wav.getnframes()/wav.getframerate(), 'track_ids':[0]}
            def audio_source(ref, track_id, asynchronous=False):
                assert not asynchronous
                return 'data:audio/wav;base64,'+base64.b64encode(self.test.registry.resolve(ref).read_bytes()).decode()
            return dict(ctx, audio_profile=audio_profile, audio_source=audio_source)

        def grants(ctx, args):
            ref = MaterialRef.from_dict(args['material_ref'])
            binding = processing_binding(ctx, ref, 'transcribe_audio', args, ctx['attempt_id'], self.test.mm.guard.status()['store_epoch'])
            return {'_processing_turn':{'payload':{'binding':binding, 'allowed_actions':['dispatch','resume','release'],
                'consent':{'kind':'explicit_processing_approval','event_id':'browser-fixture','action':'transcribe_audio'}},
                'credential':{'fixture':'synthetic'}}}
        self.test.executor.context_factory = context
        self.test.executor.grants = grants
        handle = self.test.app.handle

        def fault(request):
            if request.path == '/api/test/u10/fault' and request.method == 'POST':
                self.mode = request.json['mode']
                return 200, {'mode':self.mode, 'fixture':True}
            if request.path == '/api/test/u10/state':
                rows = self.test.service.call('jobs', {'session_id':'s1'}, self.test.identity)['jobs']
                return 200, {'jobs':rows, 'provider_calls':self.test.provider.calls, 'calls':self.calls, 'fixture':True}
            if request.path.startswith('/api/features/'):
                body = request.json
                # Never log raw bytes; the source fingerprint is enough.
                if isinstance(body, dict):
                    body = {k:v for k,v in body.items() if k!='content_base64'}
                self.calls.append({'method':request.method,'path':request.path,'body':body,'query':request.query})
                if (request.path.endswith('/attachments/lookup') and self.mode in ('upload-after','upload-none')):
                    return self.ambiguous()
                if request.path.endswith('/attachments/upload') and self.mode == 'upload-none':
                    return self.ambiguous()
                if request.path.endswith('/asr/prepare') and self.mode == 'prepare-before':
                    self.mode = 'none'
                    return self.ambiguous()
                result = handle(request)
                if request.path.endswith('/attachments/upload') and self.mode == 'upload-after':
                    return self.ambiguous()
                if request.path.endswith('/asr/prepare') and self.mode == 'prepare-after':
                    self.mode = 'none'
                    return self.ambiguous()
                return result
            return handle(request)
        self.test.app.handle = fault

    @staticmethod
    def ambiguous():
        return 503, {'error':{'code':'TEST_AMBIGUOUS_RESPONSE','message':'TEST ONLY: reply ambiguous'}}


if __name__ == '__main__':
    host = RecoveryHost()
    paths = [ROOT/'web/features/asr/feature.js', ROOT/'web/features/asr/recovery.js',
        I0/'server/app.py', I0/'web/shell/runtime.js', U09/'server/features/attachments/feature.py',
        U09/'.local/backend/adapters/multimodal/ui26_materials.py']
    print(json.dumps({'fixture':'auth/provider/draft only; actual I0/U09/Core/U10',
        'url':'http://127.0.0.1:18400','dependencies':{str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in paths if p.exists()}}), flush=True)
    try:
        host.server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        host.close()
