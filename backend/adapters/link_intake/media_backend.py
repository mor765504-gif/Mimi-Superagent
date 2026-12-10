"""Bounded host-only yt-dlp acquisition; no platform parsing is implemented here.

Library integration adapted from yt-dlp YoutubeDL.extract_info/process_info,
networking/_curlcffi.py CurlCFFIRH._send/CurlCFFIResponseAdapter and
postprocessor/ffmpeg.py FFmpegMergerPP.
https://github.com/yt-dlp/yt-dlp/tree/3a08beaf031ab68f966401ead017ac81fe8486cf
(2026.08.19), Unlicense. No extractor code is copied.
"""
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
import fcntl
import hashlib
import inspect
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from urllib.parse import urljoin

from .contracts import Candidate, LinkResolution, safe_url
from .fetch import SecureFetcher, VerifiedStage, FetchError, fingerprint, private_root

EXTRACTORS = dict(youtube='Youtube', x='Twitter', bilibili='BiliBili', instagram='Instagram', reddit='Reddit', tiktok='TikTok')
MAX_BYTES = 95 * 1024 * 1024


class MediaError(ValueError):
    def __init__(self, reason, detail=None, phases=()):
        super().__init__(reason)
        self.reason, self.detail, self.phases = reason, redact(detail or reason), list(phases)


def redact(text):
    # Exception/log text may contain signed CDN locators, Authorization or cookies.
    text = re.sub(r'https?://[^\s<>]+', '[url]', str(text))
    text = re.sub(r'(?i)(cookie|authorization|token|signature|password)\s*[:=]\s*\S+', r'\1=[redacted]', text)
    return re.sub(r'[\x00-\x08\x0b-\x1f\x7f]', '', text)[:1500]


def _post_id(source,value):
    if type(value) is not str:raise MediaError('source_binding_invalid')
    if source=='x' and re.fullmatch(r'[0-9]{1,32}',value):return value
    if source=='reddit':
        value=value.removeprefix('t3_')
        if re.fullmatch(r'[a-z0-9]{1,32}',value):return 't3_'+value
    raise MediaError('source_binding_invalid')

def _url_post_id(source,url):
    if source=='x':
        from .providers.x import _source_id
        return _post_id(source,_source_id(url))
    from .providers.reddit import _target
    target=_target(url)
    if target.comment is not None:raise MediaError('source_binding_invalid')
    return _post_id(source,target.post)

def bound_source_identity(metadata,source,source_id,requested_url,*,expected_media_id=None):
    expected=_post_id(source,source_id)
    if (_url_post_id(source,requested_url)!=expected
            or metadata.get('extractor_key')!=('Twitter' if source=='x' else 'Reddit')
            or _post_id(source,metadata.get('display_id'))!=expected
            or metadata.get('source_post_id')!=expected):raise MediaError('source_binding_invalid')
    media_id=metadata.get('media_id')
    if (type(media_id) is not str or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',media_id)
            or media_id!=metadata.get('id') or expected_media_id is not None and media_id!=expected_media_id):
        raise MediaError('source_binding_invalid')
    if metadata.get('source_url_post_id') is not None and metadata['source_url_post_id']!=expected:
        raise MediaError('source_binding_invalid')
    return dict(source_post_id=expected,media_id=media_id)

def clean_metadata(info, canonical_url):
    safe_url(canonical_url)
    result = {'schema': 'ytdlp-original-metadata-v1', 'canonical_url': canonical_url}
    for key in ('id', 'display_id', 'extractor_key', 'title', 'description', 'uploader', 'channel',
                'upload_date', 'timestamp', 'duration', 'view_count', 'like_count'):
        value = info.get(key)
        if isinstance(value, str): result[key] = redact(value) if key != 'description' else redact_description(value)
        elif type(value) in (int, float) and abs(value) < 10**16: result[key] = value
    source={'Twitter':'x','Reddit':'reddit'}.get(info.get('extractor_key'))
    if source is not None:
        try:result['source_post_id']=_post_id(source,info.get('display_id'))
        except ValueError:pass
        if type(info.get('id')) is str and re.fullmatch(r'[A-Za-z0-9_-]{1,128}',info['id']):result['media_id']=info['id']
        if info.get('webpage_url') is not None:
            try:result['source_url_post_id']=_url_post_id(source,info['webpage_url'])
            except ValueError:result['source_url_post_id']='unrecognized'
        elif info.get('source_url_post_id') is not None:result['source_url_post_id']=info['source_url_post_id']
    return result


def redact_description(value):
    return re.sub(r'https?://[^\s<>]+', '[url]', value)[:65536]


def failure_reason(text):
    text = str(text).lower()
    for reason in ('challenge_required','audio_missing','decode_failed','probe_invalid',
                   'representation_mismatch','duration_mismatch','image_count_limit','download_incomplete'):
        if reason in text:return reason
    if 'media_too_large' in text or 'size_limit' in text or 'larger than max' in text: return 'media_too_large'
    if 'unsafe_' in text or 'redirect_downgrade' in text: return 'unsafe_network'
    if any(x in text for x in ('not available in your country', 'geo-restricted', 'geographic restriction')): return 'geo_restricted'
    if any(x in text for x in ('sign in', 'login required', 'log in', 'authentication is required', 'age-restricted')): return 'login_required'
    if '403' in text: return 'http_403'
    if 'timed out' in text or 'timeout' in text or 'request_deadline' in text: return 'timeout'
    return 'unavailable'


def validate_info(info, source):
    if not isinstance(info, dict) or info.get('extractor_key') != EXTRACTORS[source]:
        raise MediaError('extractor_not_allowed')
    if info.get('_type', 'video') != 'video' or info.get('entries') is not None:
        raise MediaError('playlist_not_allowed')
    if info.get('is_live') or info.get('live_status') in ('is_live', 'is_upcoming'):
        raise MediaError('live_not_allowed')
    if info.get('availability') in ('private', 'premium_only', 'subscriber_only', 'needs_auth', 'unlisted'):
        raise MediaError('login_required')


def expected_audio(info):
    """Positive track evidence or explicit all-format silence; unknown is null."""
    formats=info.get('formats') or [info]
    codecs=[f.get('acodec') for f in formats if isinstance(f,dict)]
    if any(codec not in (None,'none','unknown') for codec in codecs):return True
    if codecs and all(codec=='none' for codec in codecs):return False
    return None


def video_manifest(validation,task):
    metadata=task/'metadata.json'
    return dict(source_snapshot_sha256=None,expected={'text':None,'media':1,'attachments':None},
        audio_expected=validation['audio_expected'],audio_observed=validation['audio_observed'],
        artifacts=[dict(validation,axis='media',role='original',filename='media.mp4'),
            dict(axis='evidence',role='original',kind='text',filename='metadata.json',
                 bytes=metadata.stat().st_size,sha256=hashlib.sha256(metadata.read_bytes()).hexdigest(),
                 mime='application/json',decode_status='ok')])


def ydl_options(task, source, max_bytes, ffmpeg):
    video, audio = int(max_bytes*.83), int(max_bytes*.16)
    return dict(_media_extractor_key=EXTRACTORS[source], allowed_extractors=[r'(?i)^' + EXTRACTORS[source] + '$'],
        force_generic_extractor=False, noplaylist=True, playlistend=1, ignoreconfig=True,
        cookiefile=None, cookiesfrombrowser=None, cachedir=False, proxy='',
        paths={'home':str(task),'temp':str(task)}, outtmpl=str(task/'media.%(ext)s'),
        restrictfilenames=True, windowsfilenames=True, overwrites=False,
        format=(f'bv[ext=mp4][protocol^=http][height<=720][filesize<=?{video}]+ba[ext=m4a][protocol^=http][filesize<=?{audio}]'
                f'/b[ext=mp4][protocol^=http][height<=720][filesize<=?{max_bytes}]'
                f'/bv[ext=mp4][protocol^=http][filesize<=?{video}]+ba[ext=m4a][protocol^=http][filesize<=?{audio}]'
                f'/b[ext=mp4][protocol^=http][filesize<=?{max_bytes}]/bv[ext=mp4][protocol^=http][filesize<=?{max_bytes}]'),
        max_filesize=max_bytes, merge_output_format='mp4', ffmpeg_location=ffmpeg,
        fixup='never', postprocessors=[],
        postprocessor_args={'merger+ffmpeg_i':['-protocol_whitelist','file,pipe']}, external_downloader={'default':'native'},
        hls_prefer_native=True, concurrent_fragment_downloads=1,
        retries=1, fragment_retries=1, extractor_retries=1, socket_timeout=20,
        js_runtimes={'node':{}}, remote_components=set(),
        quiet=True, no_warnings=True, noprogress=True, writethumbnail=False,
        writesubtitles=False, writeautomaticsub=False, writeinfojson=False,
        skip_unavailable_fragments=False, extract_flat=False)


def worker_command(url, source, task, backend, deadline=None):
    command = [sys.executable, '-m', 'adapters.link_intake.media_backend', '--worker',
            url, source, str(task), str(backend.max_bytes), str(deadline if deadline is not None else time.monotonic()+backend.timeout), backend.ffmpeg, backend.ffprobe]
    if backend.fake_ip_range is not None: command.append(str(backend.fake_ip_range))
    return command


@dataclass
class MediaBackend:
    root: object
    timeout: float = 120
    max_bytes: int = MAX_BYTES
    ffmpeg: str = '/usr/bin/ffmpeg'
    ffprobe: str = '/usr/bin/ffprobe'
    fake_ip_range: str | None = None

    def __post_init__(self):
        self.root = Path(self.root)
        if not 0 < self.timeout <= 600 or type(self.max_bytes) is not int or not 0 < self.max_bytes <= MAX_BYTES:
            raise ValueError('media_limits_invalid')

    @classmethod
    def from_env(cls, env, root):
        name=env.get('SHARE_INTAKE_MEDIA_BACKEND','')
        if not name or name=='off':return None
        if name!='ytdlp':raise ValueError('media_backend_invalid')
        return cls(root, timeout=float(env.get('SHARE_INTAKE_MEDIA_TIMEOUT_SECONDS','120')),
                   max_bytes=int(env.get('SHARE_INTAKE_MEDIA_MAX_BYTES',str(MAX_BYTES))),
                   fake_ip_range=env.get('SHARE_INTAKE_FAKE_IP_RANGE') or None)

    @contextmanager
    def task(self):
        fd=private_root(self.root);os.close(fd)
        lock=os.open(self.root/'.ytdlp.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
        task=None
        try:
            try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:raise MediaError('media_busy') from None
            task=Path(tempfile.mkdtemp(prefix='ytdlp-',dir=self.root));task.chmod(0o700)
            yield task
        finally:
            if task is not None:shutil.rmtree(task)
            os.close(lock)

    def check_output(self, path, task):
        info=path.lstat()
        if path.parent!=task or not stat.S_ISREG(info.st_mode) or path.resolve().parent!=task.resolve():
            raise MediaError('output_invalid')
        if not 0<info.st_size<=self.max_bytes:raise MediaError('media_too_large')

    def run(self,url,source,task,*,deadline=None,cancel_event=None):
        safe_url(url)
        if cancel_event is not None and cancel_event.is_set():raise FetchError('request_cancelled')
        if source not in EXTRACTORS:raise MediaError('extractor_not_allowed')
        # No shell. Own process group contains node/ffmpeg and all download threads.
        deadline=min(deadline-20,time.monotonic()+self.timeout) if deadline is not None else time.monotonic()+self.timeout
        if time.monotonic()>=deadline:raise MediaError('timeout')
        process=subprocess.Popen(worker_command(url,source,task,self,deadline),stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,start_new_session=True)
        failure=None
        group_killed=False
        def kill_group():
            nonlocal group_killed
            if group_killed:return
            try:os.killpg(process.pid,signal.SIGKILL)
            except ProcessLookupError:pass
            group_killed=True
        try:
            while process.poll() is None:
                if cancel_event is not None and cancel_event.is_set():
                    raise FetchError('request_cancelled')
                if time.monotonic()>=deadline:failure='timeout';break
                sizes=[p.lstat().st_size for p in task.rglob('*') if p.is_file() and not p.is_symlink()]
                if any(size>self.max_bytes for size in sizes) or sum(sizes)>3*self.max_bytes+1024*1024:
                    failure='media_too_large';break
                time.sleep(min(.05,max(0,deadline-time.monotonic())))
            if failure:kill_group()
            # Keep observing cancellation even after the leader exits while a
            # descendant still owns stdout. Cleanup targets this owned session.
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise FetchError('request_cancelled')
                try:
                    output=process.communicate(timeout=min(.05,max(0,deadline-time.monotonic())))[0]
                    break
                except subprocess.TimeoutExpired as exc:
                    if time.monotonic()<deadline:continue
                    failure=failure or 'timeout'
                    kill_group()
                    output=exc.output or b''
                    break
            if cancel_event is not None and cancel_event.is_set():
                raise FetchError('request_cancelled')
            # Never allow child output to grow without bound (only finite JSON receipts).
            if len(output)>65536:raise MediaError('worker_protocol_invalid')
            try:result=json.loads(output)
            except (ValueError,UnicodeError):result={}
            phases=result.get('phases',[])
            if failure:
                if not phases and (task/'phases.json').is_file():
                    try:phases=json.loads((task/'phases.json').read_text())
                    except ValueError:pass
                phase=next((r['phase'] for r in reversed(phases) if r.get('status')=='running'),'extract')
                phases.append(dict(backend='ytdlp',phase=phase,status='failed',reason=failure))
                checkpoint=task/'receipt.json'
                if checkpoint.is_file() and not checkpoint.is_symlink() and checkpoint.stat().st_size<=65536:
                    try:
                        partial=json.loads(checkpoint.read_text())
                        artifacts=partial['captured_manifest']['artifacts']
                        if any(a.get('axis')=='media' and a.get('decode_status')=='ok' for a in artifacts):
                            for artifact in artifacts:
                                name=artifact['filename']
                                if Path(name).name!=name:raise MediaError('output_invalid')
                                self.check_output(task/name,task)
                                if hashlib.sha256((task/name).read_bytes()).hexdigest()!=artifact['sha256']:
                                    raise MediaError('staged_file_changed')
                            partial.update(status='partial',reason=failure,phases=phases)
                            partial['captured_manifest'].setdefault('missing_reasons',{}).setdefault('media',[]).append(failure)
                            return partial
                    except (KeyError,ValueError,TypeError,OSError):pass
                raise MediaError(failure,phases=phases)
            if process.returncode or result.get('status') not in ('ok','partial'):
                raise MediaError(result.get('reason','unavailable'),result.get('detail'),phases)
            for artifact in result.get('captured_manifest',{}).get('artifacts',[]):
                name=artifact.get('filename','')
                if Path(name).name!=name:raise MediaError('output_invalid')
                self.check_output(task/name,task)
            if not result.get('captured_manifest'):raise MediaError('worker_protocol_invalid')
            return result
        finally:
            # Also kill descendants left behind by a child that exited normally.
            kill_group()
            process.stdout.close()
            if process.poll() is None:process.wait(timeout=1)


class MediaStageFetcher(SecureFetcher):
    """Use the frozen fetch/adopt contract for already-acquired host-owned bytes."""
    def __init__(self, fetcher):
        super().__init__(fetcher.root,resolver=fetcher.resolver, fake_ip_range=getattr(fetcher, 'fake_ip_range', None),transport=fetcher.transport,
            clock=fetcher.clock,max_bytes=fetcher.max_bytes,max_redirects=fetcher.max_redirects,deadline=fetcher.deadline,cancel_event=fetcher.cancel_event)
        self.root_identity=fetcher.root_identity
        self._captures=fetcher._captures
        self._post_bindings=fetcher._post_bindings
        self.local={}

    def register(self, candidate, path):
        root_fd=self._root_fd()
        name='stage-'+uuid.uuid4().hex
        digest=hashlib.sha256();total=0
        src=None
        try:
            src=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
            if not stat.S_ISREG(os.fstat(src).st_mode):raise MediaError('output_invalid')
            with os.fdopen(os.open(name,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600,dir_fd=root_fd),'wb') as out:
                while True:
                    self._check_deadline()
                    block=os.read(src,65536)
                    if not block:break
                    total+=len(block)
                    if total>min(self.max_bytes,MAX_BYTES):raise MediaError('media_too_large')
                    out.write(block);digest.update(block)
                out.flush();os.fsync(out.fileno());info=os.fstat(out.fileno())
            stage=VerifiedStage(name,digest.hexdigest(),total,fingerprint(info),self.clock().isoformat(),candidate.mime)
            self.verify(stage);self.local[candidate.locator]=(candidate,stage)
            return stage
        except Exception:
            try:os.unlink(name,dir_fd=root_fd)
            except FileNotFoundError:pass
            raise
        finally:
            if src is not None:os.close(src)
            os.close(root_fd)

    def fetch(self,candidate,url,*,allowed_hosts=None):
        if candidate.locator not in self.local:
            return super().fetch(candidate,url,allowed_hosts=allowed_hosts)
        self._check_deadline()
        allowed_hosts=self._allowed_hosts(allowed_hosts)
        self._check_host(url,allowed_hosts)
        from .contracts import instant
        if self.clock()>=instant(candidate.expires_at):raise FetchError('candidate_expired')
        expected,stage=self.local[candidate.locator]
        if candidate!=expected:raise FetchError('local_candidate_mismatch')
        self._check_host(stage.effective_url or url,allowed_hosts)
        if stage.bytes>self.max_bytes:raise FetchError('size_limit')
        self.verify(stage);return stage

    def cleanup_local(self,protected_stages=()):
        # Service-owned stages retain its adoption/uncertainty policy. Only
        # registrations that never reached the service are ours to dispose.
        protected={stage.name for stage in protected_stages}
        for locator,(_,stage) in tuple(self.local.items()):
            if stage.name in protected:continue
            if (self.root/stage.name).exists():
                try:self.discard(stage)
                except FetchError:continue  # Changed/unknown bytes remain owned.
            del self.local[locator]


class MediaProvider:
    """Try the library first, preserve the existing platform leaf on failure."""
    def __init__(self,source,provider,backend,fetcher,locators,phases,*,prefer_source_content=False):
        self.source,self.provider,self.backend=source,provider,backend
        self.fetcher,self.locators,self.phases=fetcher,locators,phases
        self.resolution=None;self.representation=None;self.captured_manifest=None;self.fallback_validations={}
        self.generated_metadata=None
        self.auxiliary=None
        self.backend_status=None
        self.fallback_resolution=None;self.fallback_descriptions={}
        self.prefer_source_content=prefer_source_content;self.source_content_missing=False

    @property
    def validated_assets(self):return self.fallback_validations

    def can_handle(self,url):
        if self.source=='tiktok':
            from .tiktok_media import can_handle
            return can_handle(url)
        return self.provider.can_handle(url)

    def _run_backend(self,url,task):
        run=self.backend.run
        options={'deadline':self.fetcher.deadline}
        # Inspect the actual injected port, not its inheritance: older subclasses
        # override run without cancellation support. Decide before calling it;
        # a TypeError from inside run may follow effects and must never retry.
        try:parameters=inspect.signature(run).parameters
        except (TypeError,ValueError):parameters={}
        cancel=parameters.get('cancel_event')
        if (cancel is not None and cancel.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD,inspect.Parameter.KEYWORD_ONLY)
                or any(p.kind==inspect.Parameter.VAR_KEYWORD for p in parameters.values())):
            options['cancel_event']=self.fetcher.cancel_event
        return run(url,self.source,task,**options)

    def resolve(self,url,host_ctx):
        if not self.can_handle(url):raise MediaError('unsupported_platform')
        self.fallback_resolution=None;self.fallback_validations={};self.fallback_descriptions={}
        source_error=None
        self.supplemented_assets=set();self.source_content_missing=False
        if self.source=='bilibili':
            from .bilibili_opus import select_url
            if select_url(url) is not None:
                fallback=self.provider.resolve(url,host_ctx);fallback.validate()
                self.fallback_resolution=fallback;return fallback
        if self.prefer_source_content:
            try:
                fallback=self.provider.resolve(url,host_ctx);fallback.validate()
                if fallback.source!=self.source:raise MediaError('source_binding_invalid')
                self.fallback_resolution=fallback
                return self._supplement_source_video(url,fallback)
            except Exception as exc:
                source_error=exc;self.source_content_missing=True
        try:
            self.fetcher._check_deadline()
            with self.backend.task() as task:
                result=self._run_backend(url,task)
                self.phases.extend(result['phases'])
                now=self.fetcher.clock();end=(now+timedelta(minutes=30)).isoformat()
                manifest=result['captured_manifest']
                # This normalized JSON is generated evidence, never source wire.
                metadata_raw=(task/'metadata.json').read_bytes()
                if len(metadata_raw)>128*1024:raise MediaError('metadata_invalid')
                metadata=json.loads(metadata_raw)
                if metadata!=clean_metadata(metadata,metadata.get('canonical_url')):
                    raise MediaError('metadata_invalid')
                for artifact in manifest['artifacts']:
                    if artifact['filename']=='metadata.json':
                        if (artifact['sha256']!=hashlib.sha256(metadata_raw).hexdigest()
                                or artifact['bytes']!=len(metadata_raw)):
                            raise MediaError('staged_file_changed')
                        artifact.update(role='derived',derived=True)
                content=[a for a in manifest['artifacts'] if a['filename']!='metadata.json']
                if not content:raise MediaError('media_unavailable')
                candidates=tuple(Candidate('artifact-'+str(index),artifact['kind'],artifact['mime'],
                    artifact['filename'],self.locators.issue(url,end),end)
                    for index,artifact in enumerate(content))
                for candidate,artifact in zip(candidates,content):
                    artifact['candidate_id']=candidate.candidate_id
                    self.fetcher._check_deadline()
                    stage=self.fetcher.register(candidate,task/candidate.original_name)
                    artifact=next(a for a in manifest['artifacts'] if a['filename']==candidate.original_name)
                    if stage.sha256!=artifact['sha256'] or stage.bytes!=artifact['bytes']:
                        raise MediaError('staged_file_changed')
                self.captured_manifest=manifest
                self.auxiliary=result.get('auxiliary')
                self.generated_metadata=metadata
                self.backend_status=result.get('status','ok')
                self.resolution=LinkResolution(self.source,str(metadata.get('id') or uuid.uuid4().hex),metadata.get('canonical_url',url),'image' if result['representation'].startswith('images') else 'video',
                    ' '.join((metadata.get('title') or '').split()) or None,' '.join((metadata.get('uploader') or '').split()) or None,None,'public',now.isoformat(),end,candidates)
                self.resolution.validate();self.representation=result['representation']
                return self.resolution
        except Exception as error:
            self.fetcher._check_deadline()
            exc=error if isinstance(error,MediaError) else MediaError(failure_reason(error),str(error))
            self.phases.extend(exc.phases)
            if not exc.phases:self.phases.append(dict(backend='ytdlp',phase='extract',status='failed',reason=exc.reason))
            self.phases.append(dict(backend='ytdlp',phase='fallback',status='running',reason=exc.reason,detail=exc.detail))
        if source_error is not None:raise source_error
        try:
            fallback=self.provider.resolve(url,host_ctx)
        except Exception:
            self.phases.append(dict(backend='provider',phase='fallback',status='failed',reason='provider_resolution_failed'))
            raise
        self.phases.append(dict(backend='provider',phase='fallback',status='ok',mimes=[c.mime for c in fallback.candidates]))
        fallback.validate()
        if fallback.source!=self.source:raise MediaError('source_binding_invalid')
        self.fallback_resolution=fallback
        return fallback

    def _supplement_source_video(self,url,resolution):
        """Keep the source capture; supplement one identified primary video."""
        from dataclasses import replace
        leaf=getattr(self.provider,'provider',self.provider)
        captured=getattr(leaf,'_resolved_content',(None,None))
        if captured[0]!=resolution:return resolution
        parsed=captured[1]
        targets=[a for a in parsed['assets'] if a['kind']=='video' and not a['url']
                 and not a['asset_id'].startswith(('quote_','article_'))]
        if len(targets)!=1:return resolution
        try:
            self.fetcher._check_deadline()
            with self.backend.task() as task:
                result=self._run_backend(url,task)
                self.phases.extend(result['phases'])
                metadata=json.loads((task/'metadata.json').read_text())
                bound_source_identity(metadata,self.source,resolution.source_id,url,expected_media_id=targets[0].get('media_id'))
                videos=[a for a in result['captured_manifest']['artifacts'] if a.get('axis')=='media'
                        and a.get('role')=='original' and a.get('kind')=='video' and a.get('decode_status')=='ok']
                if len(videos)!=1 or result.get('status','ok')!='ok':raise MediaError('media_incomplete')
                artifact=videos[0];asset=targets[0]
                if Path(artifact['filename']).name!=artifact['filename']:raise MediaError('output_invalid')
                self.backend.check_output(task/artifact['filename'],task)
                if len(resolution.candidates)>=64:raise MediaError('candidate_contract_limit')
                end=resolution.candidates[0].expires_at
                candidate=Candidate(asset['candidate_id'],'video',artifact['mime'],asset['asset_id']+'.mp4',
                    self.locators.issue(url,end),end)
                stage=self.fetcher.register(candidate,task/artifact['filename'])
                if stage.sha256!=artifact['sha256'] or stage.bytes!=artifact['bytes']:raise MediaError('staged_file_changed')
                resolution=replace(resolution,candidates=(*resolution.candidates,candidate));resolution.validate()
                self.supplemented_assets={asset['asset_id']}
                self.fallback_resolution=resolution;leaf._resolved_content=(resolution,parsed)
                return resolution
        except Exception as exc:
            self.fetcher._check_deadline()
            self.phases.append(dict(backend='ytdlp',phase='source_video',status='unavailable',reason=failure_reason(exc)))
            return resolution

    def describe_candidates(self,resolution):
        if resolution!=self.resolution:
            hook=getattr(type(self.provider),'describe_candidates',None)
            if callable(hook):return hook(self.provider,resolution)
            if self.source=='tiktok':
                return {candidate.candidate_id:dict(asset_id=candidate.candidate_id,
                    role='cover' if candidate.candidate_id=='cover' else 'content',priority=100)
                    for candidate in resolution.candidates}
            return {}
        return {candidate.candidate_id:dict(asset_id=Path(candidate.original_name).stem,
            role='evidence' if next(a for a in self.captured_manifest['artifacts'] if a.get('candidate_id')==candidate.candidate_id).get('axis')=='evidence' else 'content',priority=100)
            for candidate in resolution.candidates}

    def describe_original(self,resolution,candidate,stage):
        if resolution!=self.resolution:
            artifact=self.fallback_validations.get(candidate.candidate_id)
            if artifact is not None:
                self.fetcher.verify(stage)
                if artifact['sha256']!=stage.sha256:raise MediaError('staged_file_changed')
                from .media_validate import completeness
                value=completeness(dict(expected={'media':None},artifacts=[artifact],
                    source_snapshot_sha256=None,audio_expected=artifact.get('audio_expected'),
                    audio_observed=artifact.get('audio_observed')))
                value['missing_reasons'].append('fallback_source_coverage_unverified')
                return value
            hook=getattr(type(self.provider),'describe_original',None)
            if callable(hook):
                value=hook(self.provider,resolution,candidate,stage)
                if value is not None:
                    from .completeness import validate_completeness
                    self.fallback_descriptions[candidate.candidate_id]=validate_completeness(value,stage.sha256)
                return value
            self.fetcher.verify(stage)
            return dict(requested_scope='media',required=['media'],source_snapshot_sha256=stage.sha256,
                missing_reasons=[],**{axis:dict(status='unknown',expected=None,observed=None)
                    for axis in ('text','media','attachments')})
        self.fetcher.verify(stage)
        artifact=next((a for a in self.captured_manifest['artifacts']
                       if a.get('candidate_id')==candidate.candidate_id),None)
        if artifact is None or artifact['sha256']!=stage.sha256 or artifact['bytes']!=stage.bytes:
            raise MediaError('staged_file_changed')
        from .media_validate import completeness
        if candidate.original_name=='metadata.json':
            return dict(requested_scope='media',required=['media'],source_snapshot_sha256=stage.sha256,
                missing_reasons=[],**{axis:dict(status='unknown',expected=None,observed=None)
                    for axis in ('text','media','attachments')})
        manifest=dict(expected={'media':1},artifacts=[artifact],source_snapshot_sha256=None,
            audio_expected=artifact.get('audio_expected'),audio_observed=artifact.get('audio_observed'))
        return completeness(manifest)

    def describe_fallback(self,resolution,adopted_ids):
        """Settle source evidence against adopted assets, never the last file."""
        if resolution!=self.fallback_resolution:raise MediaError('source_binding_invalid')
        from copy import deepcopy
        from .media_validate import completeness
        hints=self.describe_candidates(resolution)
        originals={hints.get(cid,{}).get('asset_id',cid):artifact
            for cid,artifact in self.fallback_validations.items()
            if cid in adopted_ids and artifact['role']=='original'}
        observed=len(originals)
        descriptions=[value for cid,value in self.fallback_descriptions.items() if cid in adopted_ids]
        value=(deepcopy(descriptions[0]) if len(descriptions)==1 else
            completeness(dict(expected={'media':None},artifacts=list(originals.values()),source_snapshot_sha256=None)))
        expected=value['media']['expected']
        gaps=[g for g in value['missing_reasons'] if g!='media_adoption_pending']
        if len(descriptions)!=1 or expected is None:
            gaps.append('fallback_source_coverage_unverified');status='unknown'
        elif value['media']['status'] in ('unknown','unavailable'):
            status=value['media']['status']
        else:
            status='complete' if observed==expected and not gaps else 'partial'
            if observed!=expected:gaps.append('fallback_asset_not_adopted')
        if any(a['kind']=='video' and a.get('audio_observed') is not True and a.get('audio_expected') is not False for a in originals.values()):
            gaps.append('source_audio_unknown');status='unknown' if status=='complete' else status
        value['media']=dict(status=status,expected=expected,observed=observed)
        value['missing_reasons']=list(dict.fromkeys(gaps))
        return value

    def validate_original(self,resolution,candidate,stage):
        if resolution!=self.resolution:
            if (resolution!=self.fallback_resolution or resolution.source!=self.source
                    or candidate not in resolution.candidates):raise MediaError('source_binding_invalid')
            resolution.validate();candidate.validate();self.fetcher.verify(stage)
            if candidate.mime in ('text/html','application/json','text/plain'):
                hook=getattr(type(self.provider),'validate_original',None)
                if not callable(hook) or hook(self.provider,resolution,candidate,stage) is not None:
                    raise MediaError('original_identity_invalid')
                self.fetcher.verify(stage)
                return None
            if candidate.kind in ('video','audio','image'):
                from .media_validate import validate_media
                hook=getattr(self.provider,'original_expectations',None)
                expectations=(hook(resolution,candidate) if callable(hook) else None) or {}
                artifact=validate_media(self.fetcher.root/stage.name,kind=candidate.kind,
                    audio_expected=expectations.get('audio_expected'),expected_duration=expectations.get('expected_duration'),
                    deadline=self.fetcher.deadline,ffmpeg=self.backend.ffmpeg,ffprobe=self.backend.ffprobe)
                from .media_validate import validate_source_dimensions
                validate_source_dimensions(artifact,expectations)
                self.fetcher.verify(stage)
                if (artifact['mime']!=candidate.mime or artifact['sha256']!=stage.sha256
                        or artifact['bytes']!=stage.bytes):raise MediaError('representation_mismatch')
                role=self.describe_candidates(resolution).get(candidate.candidate_id,{}).get('role')
                artifact.update(axis='media',role='cover' if role=='cover' or candidate.candidate_id=='cover' else 'original')
                self.fallback_validations[candidate.candidate_id]=artifact
                return None
            raise MediaError('representation_mismatch')
        self.fetcher.verify(stage)
        artifact=next((a for a in self.captured_manifest['artifacts']
                       if a.get('candidate_id')==candidate.candidate_id),None)
        if (candidate not in resolution.candidates or artifact is None
                or artifact['sha256']!=stage.sha256 or artifact['bytes']!=stage.bytes
                or artifact['mime']!=candidate.mime or artifact.get('decode_status')!='ok'):
            raise MediaError('staged_file_changed')
        if artifact.get('content_kind')=='native_subtitle':
            from .youtube_auxiliary import validate_subtitle
            if artifact.get('source')!=resolution.source or artifact.get('source_id')!=resolution.source_id:
                raise MediaError('source_binding_invalid')
            validate_subtitle((self.fetcher.root/stage.name).read_bytes(),resolution.source)
            self.fetcher.verify(stage)
        return None


def secure_ydl_class(fetcher):
    """Only guarded curl transport is installed; default handlers cannot fall back."""
    os.environ['YTDLP_NO_PLUGINS']='1'
    import yt_dlp
    from yt_dlp.globals import plugin_dirs
    plugin_dirs.value=[]
    from yt_dlp.networking._curlcffi import CurlCFFIRH, CurlCFFIResponseAdapter
    from yt_dlp.networking.exceptions import HTTPError, TransportError
    from curl_cffi import requests, CurlOpt

    class PinnedCurlRH(CurlCFFIRH):
        def _send(self,request):
            url=request.url;method=request.method;data=request.data
            headers=self._get_impersonate_headers(request)
            headers={k:v for k,v in headers.items() if k.lower() not in ('host','cookie','proxy-authorization')}
            try:
                for hop in range(fetcher.max_redirects+1):
                    fetcher._check_deadline();addresses=fetcher._addresses(url)
                    parsed=safe_url(url,ephemeral=True);host=parsed.hostname.encode('idna').decode('ascii')
                    port=parsed.port or (443 if parsed.scheme=='https' else 80)
                    # RESOLVE preserves TLS SNI/hostname verification and pins the connection.
                    ip=sorted(addresses,key=lambda address:(':' in address,address))[0];ip='['+ip+']' if ':' in ip else ip
                    session=requests.Session(trust_env=False,cookies=self._get_cookiejar(request),curl_options={CurlOpt.RESOLVE:[f'{host}:{port}:{ip}'],
                        CurlOpt.PROXY:'',CurlOpt.NOPROXY:'*'})
                    remaining=max(.01,min(20,fetcher.deadline-time.monotonic()))
                    try:
                        response=session.request(method,url,headers=headers,data=data,allow_redirects=False,
                        stream=True,timeout=remaining,verify=True,
                            impersonate=self._SUPPORTED_IMPERSONATE_TARGET_MAP.get(self._get_request_target(request)))
                    except Exception:
                        session.close();raise
                    if hasattr(fetcher,'media_events') and len(fetcher.media_events)<32:
                        fetcher.media_events.append(dict(host=host,http_status=response.status_code))
                    if response.status_code in (301,302,303,307,308):
                        location=response.headers.get('location');response.close();session.close()
                        if not location or hop==fetcher.max_redirects:raise FetchError('redirect_limit')
                        next_url=urljoin(url,location);fetcher._addresses(next_url)
                        if parsed.scheme=='https' and safe_url(next_url,ephemeral=True).scheme!='https':
                            raise FetchError('redirect_downgrade')
                        if safe_url(next_url,ephemeral=True).hostname!=host:
                            headers={k:v for k,v in headers.items() if k.lower()!='authorization'}
                        if response.status_code==303 or (response.status_code in (301,302) and method=='POST'):
                            method='GET';data=None
                        url=next_url;continue
                    adapter=CurlCFFIResponseAdapter(response)
                    original_close=adapter.close
                    def close():
                        try:original_close()
                        finally:session.close()
                    adapter.close=close
                    if not 200<=adapter.status<300:raise HTTPError(adapter)
                    original_read=adapter.read;total=0;catalog_bytes=[];catalog_recorded=False
                    catalog_binding=getattr(fetcher,'aux_catalog_binding',None)
                    from urllib.parse import parse_qs
                    query=parse_qs(parsed.query)
                    capture_catalog=(parsed.scheme=='https' and parsed.hostname=='api.bilibili.com'
                        and parsed.path=='/x/player/wbi/v2' and len(query.get('cid',[]))==1)
                    def read(amt=None):
                        nonlocal total,catalog_recorded
                        fetcher._check_deadline()
                        blocks=[]
                        while True:
                            block=original_read(min(amt if amt is not None else 65536,fetcher.max_bytes-total+1))
                            total+=len(block)
                            if total>fetcher.max_bytes:adapter.close();raise FetchError('size_limit')
                            blocks.append(block)
                            if capture_catalog:
                                catalog_bytes.append(block)
                                if total>2*1024*1024:adapter.close();raise FetchError('size_limit')
                                if not block and not catalog_recorded:
                                    catalog_recorded=True
                                    cid=query['cid'][0];bvid=query['bvid'][0] if len(query.get('bvid',[]))==1 else None
                                    if ('bvid' not in query and catalog_binding is not None
                                            and query.get('aid')==[str(catalog_binding['aid'])]
                                            and cid==str(catalog_binding['cid'])):
                                        bvid=catalog_binding['bvid']
                                    if cid.isdecimal():
                                        fetcher.aux_catalogs.append(dict(cid=int(cid),bvid=bvid,raw=b''.join(catalog_bytes)))
                            fetcher._check_deadline()
                            if amt is not None or not block:break
                        return b''.join(blocks)
                    adapter.read=read
                    return adapter
            except (HTTPError,TransportError):raise
            except Exception as exc:raise TransportError(cause=exc) from exc

    class RestrictedYDL(yt_dlp.YoutubeDL):
        def get_info_extractor(self,ie_key):
            # yt-dlp can dynamically instantiate a redirect's explicit ie_key;
            # guard that path as well as the default extractor registry.
            if ie_key!=self.params['_media_extractor_key']:raise MediaError('extractor_not_allowed')
            extractor=super().get_info_extractor(ie_key)
            if ie_key=='BiliBili':
                from .auxiliary_capture import record_bilibili_selection
                # The library normally converts/fetches SRT during extraction.
                # Record its selected native arguments, then acquire JSON only
                # after the selected media is validated and checkpointed.
                if not getattr(extractor,'_link12_aux_capture',False):
                    extractor._link12_aux_capture=True
                    native={}
                    original_search=extractor._search_json
                    original_extract=extractor._real_extract
                    original_chapters=extractor._get_chapters
                    def search(*args,**kwargs):
                        nonlocal native
                        result=original_search(*args,**kwargs)
                        if len(args)>2 and args[2]=='initial state' and isinstance(result,dict):
                            data=result.get('videoData',result.get('videoInfo'))
                            native=data if isinstance(data,dict) else {}
                        return result
                    def extract(*args,**kwargs):
                        nonlocal native
                        native={}
                        try:return original_extract(*args,**kwargs)
                        finally:native={}
                    def selected_part(bvid,cid):
                        # Return proof and conflict separately: missing optional
                        # evidence may use an explicit _pN, ambiguity may not.
                        if native.get('bvid')!=bvid:return None,bool(native)
                        pages=native.get('pages')
                        if pages is None or pages==[]:
                            # Pinned _real_extract uses videoData.cid only for
                            # an unqualified single-P selection.
                            if 'cid' not in native:return None,False
                            return (1,False) if type(native['cid']) is int and native['cid']==cid else (None,True)
                        if not isinstance(pages,list):return None,True
                        identities=[];labels=[]
                        explicit=all(isinstance(row,dict) and 'page' in row for row in pages)
                        implicit=all(isinstance(row,dict) and 'page' not in row for row in pages)
                        if not (explicit or implicit):return None,True
                        for index,row in enumerate(pages,1):
                            page_cid=row.get('cid');part=row.get('page',index)
                            if type(page_cid) is not int or page_cid<=0 or type(part) is not int or part<=0:
                                return None,True
                            identities.append(page_cid);labels.append(part)
                        if len(set(identities))!=len(identities) or len(set(labels))!=len(labels):return None,True
                        if cid not in identities:return None,True
                        return labels[identities.index(cid)],False
                    def chapters(aid,cid):
                        bvid=native.get('bvid');previous=getattr(fetcher,'aux_catalog_binding',None)
                        binding=(dict(aid=aid,bvid=bvid,cid=cid) if type(aid) is int and aid>0
                            and type(native.get('aid')) is int and native['aid']==aid
                            and type(cid) is int and cid>0 and type(bvid) is str
                            and re.fullmatch(r'BV[A-Za-z0-9]{10}',bvid) and selected_part(bvid,cid)[0] is not None else None)
                        fetcher.aux_catalog_binding=binding
                        try:return original_chapters(aid,cid)
                        finally:fetcher.aux_catalog_binding=previous
                    extractor._search_json=search
                    extractor._real_extract=extract
                    extractor._get_chapters=chapters
                    def subtitles(bvid,cid):
                        part,conflict=selected_part(bvid,cid)
                        return record_bilibili_selection(fetcher,bvid,cid,
                            selected_part=part,selected_part_conflict=conflict)
                    extractor.extract_subtitles=subtitles
            if ie_key=='TikTok':
                def refuse_challenge(*args,**kwargs):raise MediaError('challenge_required')
                extractor._solve_challenge_and_set_cookies=refuse_challenge
            return extractor

        def build_request_director(self,handlers,preferences=None):
            return super().build_request_director([PinnedCurlRH])

        def add_post_processor(self,pp,when='post_process'):
            from yt_dlp.postprocessor.ffmpeg import FFmpegMergerPP
            if type(pp) is not FFmpegMergerPP:raise MediaError('postprocessor_not_allowed')
            return super().add_post_processor(pp,when)

        def run_pp(self,pp,infodict):
            from yt_dlp.postprocessor.ffmpeg import FFmpegMergerPP
            from yt_dlp.postprocessor.movefilesafterdownload import MoveFilesAfterDownloadPP
            if type(pp) is MoveFilesAfterDownloadPP:
                # home==temp and fixed outtmpl: no move is required or executed.
                home=Path(self.params['paths']['home']).resolve()
                if Path(infodict['filepath']).resolve().parent!=home:
                    raise MediaError('output_invalid')
                for old,new in infodict.get('__files_to_move',{}).items():
                    if Path(old).resolve().parent!=home or (new and Path(new).resolve()!=Path(old).resolve()):
                        raise MediaError('output_invalid')
                return infodict
            if type(pp) is not FFmpegMergerPP:raise MediaError('postprocessor_not_allowed')
            return super().run_pp(pp,infodict)

        def dl(self,name,info,subtitle=False,test=False):
            from yt_dlp.downloader import get_suitable_downloader
            from yt_dlp.downloader.http import HttpFD
            from yt_dlp.downloader.dash import DashSegmentsFD
            if get_suitable_downloader(info,self.params) not in (HttpFD,DashSegmentsFD):
                raise MediaError('downloader_not_allowed')
            return super().dl(name,info,subtitle,test)
    return RestrictedYDL


def _video_worker(url,source,task,max_bytes,deadline,ffmpeg,ffprobe,fake_ip_range=None):
    phases=[]
    def phase(name,status,**fields):
        phases.append(dict(backend='ytdlp',phase=name,status=status,**fields))
        (task/'phases.json').write_text(json.dumps(phases))
    current='extract'
    try:
        os.umask(0o077)
        phase('extract','running')
        if not Path(ffmpeg).is_file() or not Path(ffprobe).is_file():raise MediaError('media_tools_missing')
        policy=SecureFetcher(task,max_bytes=max_bytes,deadline=deadline,fake_ip_range=fake_ip_range)
        policy.media_events=[]
        policy.aux_catalogs=[]
        YDL=secure_ydl_class(policy)
        opts=ydl_options(task,source,max_bytes,ffmpeg)
        from yt_dlp.networking.impersonate import ImpersonateTarget
        if source in ('bilibili','reddit'):opts['impersonate']=ImpersonateTarget(client='chrome')
        class Logger:
            def debug(self,msg):pass
            def warning(self,msg):pass
            def error(self,msg):pass
        opts['logger']=Logger()
        def progress(data):
            downloaded=data.get('downloaded_bytes') or 0
            if downloaded>max_bytes:raise MediaError('media_too_large')
        def postprocess(data):
            nonlocal current
            if data.get('postprocessor')!='Merger':raise MediaError('postprocessor_not_allowed')
            if current=='download':phase('download','ok')
            current='merge'
            phase('merge','running' if data['status']=='started' else 'ok')
        opts['progress_hooks']=[progress];opts['postprocessor_hooks']=[postprocess]
        with YDL(opts) as ydl:
            info=ydl.extract_info(url,download=False)
            validate_info(info,source);phase('extract','ok',http=policy.media_events.copy())
            current='download';phase('download','running')
            ydl.process_info(info)
            path=task/'media.mp4'
            if not path.is_file():raise MediaError('media_too_large' if info.get('filesize',0)>max_bytes else 'download_incomplete')
            if path.stat().st_size>max_bytes:raise MediaError('media_too_large')
            if current!='merge':phase('download','ok')
            if current!='merge':phase('merge','not_required')
            current='validate';phase('validate','running')
            from .media_validate import validate_media
            validation=validate_media(path,kind='video',audio_expected=expected_audio(info),
                deadline=deadline,expected_duration=info.get('duration'),ffmpeg=ffmpeg,ffprobe=ffprobe,max_bytes=max_bytes)
            streams=validation['streams'];audio=validation['audio_observed']
            phase('validate','ok',validation=validation)
            (task/'metadata.json').write_text(json.dumps(clean_metadata(info,url),ensure_ascii=False,allow_nan=False))
            manifest=video_manifest(validation,task)
            manifest['missing_reasons']={'text':['subtitle_capture_unavailable']}
            checkpoint=dict(status='partial',representation='video+audio' if audio else 'video',phases=phases,
                captured_manifest=manifest,auxiliary=None)
            temporary=task/'receipt.tmp';temporary.write_text(json.dumps(checkpoint,ensure_ascii=False));temporary.replace(task/'receipt.json')
            from .auxiliary_capture import capture_auxiliary,auxiliary_error_is_recoverable
            try:auxiliary,aux_artifacts=capture_auxiliary(info,url,source,policy,task,catalogs=policy.aux_catalogs,
                remaining_bytes=max(0,max_bytes-validation['bytes']))
            except ValueError as exc:
                if not auxiliary_error_is_recoverable(exc):raise
                auxiliary=None;aux_artifacts=[]
            if auxiliary is not None:
                manifest['artifacts'].extend(aux_artifacts)
                manifest['expected']['text']=auxiliary['expected_subtitles']
                manifest.setdefault('missing_reasons',{})['text']=auxiliary['missing_reasons']
                auxiliary={k:auxiliary[k] for k in ('source','source_id','scope','requested_part','selected_audio',
                    'expected_subtitles','subtitle_query_status','missing_reasons') if k in auxiliary}
        return dict(status='ok',representation='video+audio' if audio else 'video',phases=phases,
                    bytes=validation['bytes'],sha256=validation['sha256'],duration=validation['duration'],
                    streams=streams,audio_expected=validation['audio_expected'],audio_observed=audio,
                    validation=validation,captured_manifest=manifest,auxiliary=auxiliary)
    except Exception as exc:
        reason=exc.reason if isinstance(exc,MediaError) else (str(exc) if exc.__class__.__name__=='MediaValidationError' else failure_reason(exc))
        phase(current,'failed',reason=reason,http=getattr(locals().get('policy'),'media_events',[]))
        return dict(status='failed',reason=reason,detail=exc.detail if isinstance(exc,MediaError) else redact(exc),phases=phases)


def worker(url,source,task,max_bytes,deadline,ffmpeg,ffprobe,fake_ip_range=None):
    if source!='tiktok':return _video_worker(url,source,task,max_bytes,deadline,ffmpeg,ffprobe,fake_ip_range)
    try:
        from .tiktok_media import acquire
        policy=SecureFetcher(task,max_bytes=max_bytes,deadline=deadline,fake_ip_range=fake_ip_range)
        return acquire(url,task,policy,ffmpeg=ffmpeg,ffprobe=ffprobe)
    except Exception as exc:
        reason=exc.reason if isinstance(exc,MediaError) else failure_reason(exc)
        return dict(status='failed',reason=reason,detail=redact(exc),
                    phases=[dict(backend='mimi-tiktok',phase='extract',status='failed',reason=reason)])


if __name__=='__main__':
    # -m executes as __main__; the TikTok companion must share these exception types.
    sys.modules['adapters.link_intake.media_backend']=sys.modules[__name__]
    if len(sys.argv) not in (9,10) or sys.argv[1]!='--worker':raise SystemExit(2)
    _,_,url,source,task,limit,deadline,ffmpeg,ffprobe,*extra=sys.argv
    if len(extra)>1: raise ValueError('worker_arguments_invalid')
    result=worker(url,source,Path(task),int(limit),float(deadline),ffmpeg,ffprobe,extra[0] if extra else None)
    print(json.dumps(result,allow_nan=False))
    raise SystemExit(0 if result['status'] in ('ok','partial') else 1)
