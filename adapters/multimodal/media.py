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
import subprocess
import time
import wave
from adapters.capability_contracts import MaterialRef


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
    def __init__(self, registry, *, runner=bounded_run): self.registry,self.runner=registry,runner
    def _path(self, ref):
        self.registry.content(ref)  # Full MaterialRef + owner + hash + MIME checks.
        return str(self.registry.resolve(ref))
    def probe(self, ref):
        response=self.runner(['/usr/bin/ffprobe','-v','error','-protocol_whitelist','file,pipe',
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
        if profile['duration_s']>60: raise PermissionError('long_audio_hosting_unavailable')
        if track_id not in {r['track_id'] for r in profile['audio_tracks']}:
            raise PermissionError('audio_track_denied')
        result=self.runner(['/usr/bin/ffmpeg','-nostdin','-v','error','-protocol_whitelist','file,pipe',
            '-i',self._path(ref),'-map','0:'+str(track_id),'-ac','1','-ar','8000',
            '-f','s16le','pipe:1'],timeout=30,max_bytes=960000)
        stream=io.BytesIO()
        with wave.open(stream,'wb') as output:
            output.setnchannels(1); output.setsampwidth(2); output.setframerate(8000)
            output.writeframes(result.stdout)
        return stream.getvalue()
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
