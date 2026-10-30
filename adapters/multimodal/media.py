"""Optional installed FFmpeg ports; no installer, uploads or remote demuxers.

Every subprocess consumes registered, integrity-checked local originals. Bound
wall time and output memory; extracted artifacts remain in the private registry.
"""
from datetime import datetime, timezone
import hashlib
import io
import json
import math
import os
from pathlib import Path
import selectors
import shutil
import subprocess
import tempfile
import time
import wave
import threading
from contextlib import contextmanager
from copy import deepcopy
from uuid import uuid4
from adapters.capability_contracts import MaterialRef


class ExtractionCapabilities:
    """Host-owned, short-lived attestation for an actual extraction invocation.

    Constructed with the existing native signer and event by trusted host code;
    never expose this object or signer as an MCP tool. The capability exists
    only within the operation holding the live material and processing fences.
    """
    def __init__(self, tools, signer, event):
        self.tools, self.signer, self.event = tools, signer, deepcopy(event)
        self._lock = threading.RLock()
        self._active = {}

    @contextmanager
    def extract(self, parent, track, guard, store):
        if type(track) is not int or track < 0 or store.material_ref != parent:
            raise PermissionError('extraction_binding_mismatch')
        guard.check(parent)
        store._check('dispatch')
        if store.load(store.attempt_id) is not None:
            raise PermissionError('derived_attempt_exists')
        child = self.tools.extract_audio(parent, track)
        guard.check(parent)
        store._check('dispatch')
        relation = dict(parent=parent.to_dict(), child=child.to_dict(), track=track,
            operation='extract_audio', task=store._ctx['task_ref'], attempt=store.attempt_id,
            processing_binding=deepcopy(store._origin), arguments=deepcopy(store._arguments))
        payload = dict(original_query=deepcopy(guard.query),
            processing_query=dict(ticket=store._authority._ticket, binding=deepcopy(store._authority.binding)),
            relation=relation)
        token = uuid4().hex
        with self._lock:
            self._active[token] = (payload, guard, store, parent)
        try:
            response = guard.client.call_sync('material_derived_register', dict(capability=token, **payload), {})
            if response != {'status':'ok', 'data':{'registered': True}}:
                raise PermissionError('derived_registration_required')
            # Persist the exact MM attempt before exposing the child to a reader.
            store.create_extracted(child, relation, guard)
            yield token, deepcopy(payload), child
        finally:
            with self._lock:
                self._active.pop(token, None)

    def attest(self, token, payload):
        with self._lock:
            row = self._active.get(token)
            if row is None or row[0] != payload:
                raise PermissionError('current_extraction_capability_required')
        _, guard, store, parent = row
        guard.check(parent)
        store._check('dispatch')
        if not self.matches(token, payload):
            raise PermissionError('current_extraction_capability_required')
        frozen = dict(capability=token, **deepcopy(payload))
        return dict(payload=frozen, credential=self.signer.issue(self.event, 'material_derived_register', frozen))

    def matches(self, token, payload):
        with self._lock:
            row = self._active.get(token)
            return row is not None and row[0] == payload


class RemoteExtractionCapabilities:
    """MM-side extractor; native signing and active token remain in SchoolBroker."""
    def __init__(self, tools, preparation):
        from .production import PreparedExtractionInvocation
        if type(preparation) is not PreparedExtractionInvocation:
            raise ValueError('extraction_preparation_required')
        preparation.check()
        self.tools, self.preparation = tools, preparation

    @contextmanager
    def extract(self, parent, track, guard, store):
        if type(track) is not int or track < 0 or store.material_ref != parent:
            raise PermissionError('extraction_binding_mismatch')
        self.preparation.check(); guard.check(parent); store._check('dispatch')
        if store.load(store.attempt_id) is not None:
            raise PermissionError('derived_attempt_exists')
        child = self.tools.extract_audio(parent, track)
        self.preparation.check(); guard.check(parent); store._check('dispatch')
        relation = dict(parent=parent.to_dict(), child=child.to_dict(), track=track,
            operation='extract_audio', task=store._ctx['task_ref'], attempt=store.attempt_id,
            processing_binding=deepcopy(store._origin), arguments=deepcopy(store._arguments))
        payload = dict(original_query=deepcopy(guard.query),
            processing_query=dict(ticket=store._authority._ticket, binding=deepcopy(store._authority.binding)),
            relation=relation)
        client = self.preparation.client
        handle = self.preparation.invocation['handle']
        response = client.call_sync('native_extraction_attest', dict(handle=handle, payload=payload), {})
        token = response['data']['token']
        try:
            result = self.attest(token, payload)
            if result != {'status':'ok', 'data':{'registered':True}}:
                raise PermissionError('derived_registration_required')
            self.preparation.check(); store.create_extracted(child, relation, guard)
            yield token, deepcopy(payload), child
        finally:
            client.call_sync('native_extraction_release', dict(handle=handle, token=token), {})

    def attest(self, token, payload):
        """Ask the broker to sign and register; signing material stays there."""
        return self.preparation.client.call_sync('material_derived_register',
            dict(capability=token, **payload), {})

    def matches(self, token, payload):
        return self.preparation.client.call_sync('native_extraction_matches',
            dict(token=token, payload=payload), {}) == {'status':'ok', 'data':{'allowed':True}}


def bounded_run(argv, *, timeout=30, max_bytes=1024*1024):
    with subprocess.Popen(argv,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as process:
        selector=selectors.DefaultSelector(); selector.register(process.stdout,selectors.EVENT_READ)
        deadline=time.monotonic()+timeout; output=bytearray()
        try:
            while selector.get_map():
                remaining=deadline-time.monotonic()
                if remaining<=0: raise ValueError('media_timeout')
                for key,_ in selector.select(min(remaining,1)):
                    chunk=os.read(key.fileobj.fileno(),65536)
                    if not chunk: selector.unregister(key.fileobj); continue
                    output.extend(chunk)
                    if len(output)>max_bytes: raise ValueError('media_output_too_large')
            if process.wait(timeout=max(.001,deadline-time.monotonic())) != 0:
                raise ValueError('media_command_failed')
            return type('MediaOutput',(),{'stdout':bytes(output)})()
        except BaseException:
            process.kill(); process.wait(); raise
        finally: selector.close()


class MediaTools:
    def __init__(self, registry, *, runner=bounded_run, max_duration_s=7200, max_audio_bytes=100*1024*1024):
        self.registry,self.runner=registry,runner
        self.max_duration_s,self.max_audio_bytes=max_duration_s,max_audio_bytes
    def _binary(self, name):
        path=shutil.which(name)
        if path is None:
            # Custom runners are trusted synthetic ports, do not require binaries.
            if self.runner is not bounded_run: return '/usr/bin/'+name
            raise ValueError(name+'_unavailable')
        return path
    def _path(self, ref):
        self.registry.content(ref)  # Full MaterialRef + owner + hash + MIME checks.
        return str(self.registry.resolve(ref))
    def probe(self, ref):
        self._binary('ffmpeg')
        response=self.runner([self._binary('ffprobe'),'-v','error','-protocol_whitelist','file,pipe',
            '-show_format','-show_streams','-of','json',self._path(ref)],timeout=30,max_bytes=65536)
        value=json.loads(response.stdout)
        duration=float(value['format']['duration'])
        if not math.isfinite(duration) or duration<=0: raise ValueError('media_duration_unknown')
        def tracks(kind):
            return [dict(track_id=s['index'],language=s.get('tags',{}).get('language'))
                for s in value['streams'] if s.get('codec_type')==kind]
        return dict(duration_s=duration,audio_tracks=tracks('audio'),subtitle_tracks=tracks('subtitle'))
    def decode_audio(self, ref, track_id):
        profile=self.probe(ref)
        if profile['duration_s']>self.max_duration_s: raise ValueError('audio_duration_exceeds_limit')
        if math.ceil(profile['duration_s']*16000)*2+44 > self.max_audio_bytes:
            raise ValueError('media_output_too_large')
        if track_id not in {r['track_id'] for r in profile['audio_tracks']}:
            raise PermissionError('audio_track_denied')
        result=self.runner([self._binary('ffmpeg'),'-nostdin','-v','error','-protocol_whitelist','file,pipe',
            '-i',self._path(ref),'-map','0:'+str(track_id),'-t',str(self.max_duration_s),'-ac','1','-ar','16000',
            '-f','s16le','pipe:1'],timeout=120,max_bytes=self.max_audio_bytes-44)
        # Private, unlinked scratch file in the owner's 0700 registry. It is
        # closed on every exit; only the registered derivative is retained.
        with tempfile.TemporaryFile(dir=self.registry.root,prefix='.mm-audio-') as stream:
            with wave.open(stream,'wb') as output:
                output.setnchannels(1); output.setsampwidth(2); output.setframerate(16000)
                output.writeframes(result.stdout)
            stream.seek(0)
            return stream.read(self.max_audio_bytes+1)
    def _derived(self, ref, raw, mime, name, tag, category):
        digest=hashlib.sha256(raw).hexdigest()
        source={**ref.source_ref, 'multimodal_derivation':{'parent_blob_ref':ref.blob_ref,'operation':tag}}
        # MaterialRef identifies the exact stored artifact bytes; derivation
        # provenance lives in source_ref and the video's derived EvidenceItem.
        child=MaterialRef(source,ref.revision,digest,mime,name,
            'blob:media-'+hashlib.sha256((ref.blob_ref+tag+digest).encode()).hexdigest(),
            ref.fetched_at,(), 'original')
        return self.registry.register(child,raw,category=category)
    def extract_audio(self, ref, track_id):
        profile=self.probe(ref)
        if profile['duration_s'] > self.max_duration_s:
            raise ValueError('audio_duration_exceeds_limit')
        if track_id not in {row['track_id'] for row in profile['audio_tracks']}:
            raise PermissionError('audio_track_denied')
        if profile['duration_s'] > 60:
            raw=self.runner([self._binary('ffmpeg'),'-nostdin','-v','error','-protocol_whitelist','file,pipe',
                '-i',self._path(ref),'-map','0:'+str(track_id),'-t',str(self.max_duration_s),
                '-ac','1','-ar','16000','-c:a','libmp3lame','-b:a','32k','-f','mp3','pipe:1'],
                timeout=120,max_bytes=self.max_audio_bytes).stdout
            if len(raw)>self.max_audio_bytes: raise ValueError('media_output_too_large')
            return self._derived(ref,raw,'audio/mpeg','track.mp3','track:'+str(track_id),'audio')
        return self._derived(ref,self.decode_audio(ref,track_id),'audio/wav','track.wav',
                             'track:'+str(track_id),'audio')
    def extract_frames(self, ref, timestamps_s):
        if len(timestamps_s)>4: raise ValueError('frame_budget_exhausted')
        values=[]
        for stamp in timestamps_s:
            if type(stamp) not in (int,float) or not math.isfinite(stamp) or stamp<0:
                raise ValueError('invalid_frame_time')
            raw=self.runner(['/usr/bin/ffmpeg','-nostdin','-v','error','-protocol_whitelist','file,pipe',
                '-ss',str(stamp),'-i',self._path(ref),'-frames:v','1',
                '-vf',"scale=w='min(1024,iw)':h='min(1024,ih)':force_original_aspect_ratio=decrease",
                '-f','image2pipe','-c:v','png','pipe:1'],timeout=30,max_bytes=1024*1024).stdout
            child=self._derived(ref,raw,'image/png','frame.png','frame:'+str(stamp),'video')
            values.append(dict(t_s=stamp,material_ref=child))
        return values
    def read_subtitles(self, ref, track_id):
        profile=self.probe(ref)
        if track_id not in {r['track_id'] for r in profile['subtitle_tracks']}:
            raise PermissionError('subtitle_track_denied')
        raw=self.runner(['/usr/bin/ffmpeg','-nostdin','-v','error','-protocol_whitelist','file,pipe',
            '-i',self._path(ref),'-map','0:'+str(track_id),'-f','srt','pipe:1'],
            timeout=30,max_bytes=1024*1024).stdout.decode('utf-8')
        import re
        def seconds(v):
            h,m,s,ms=[int(n) for n in re.split('[:,]',v)]
            return h*3600+m*60+s+ms/1000
        rows=[]
        for block in re.split(r'\n\s*\n',raw.strip()):
            lines=block.splitlines()
            if len(lines)<3: raise ValueError('subtitle_invalid')
            match=re.fullmatch(r'(\d+:\d+:\d+,\d+) --> (\d+:\d+:\d+,\d+)',lines[1])
            if not match: raise ValueError('subtitle_timestamp_invalid')
            rows.append(dict(start_s=seconds(match[1]),end_s=seconds(match[2]),text='\n'.join(lines[2:])))
        return rows
