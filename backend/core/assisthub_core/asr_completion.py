"""Trusted Core-only archive resolver for native ASR transcript completion."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

from adapters.capability_contracts import CapabilityResult, MaterialRef, ProviderJob
from adapters.multimodal.production import MMJobStore, MaterialRegistry, read_json
from adapters.multimodal.asr_coverage import wav_input
from adapters.multimodal.asr_filetrans_coverage import wav_observation
from adapters.secretary_school.broker import BrokerClient
from deploy.mimi_cli.enterprise_binding import CurrentPolicyProjection
from .enterprise_auth.policy import Policy
from .enterprise_meetings.asr_bridge import ASRAudioBoundsError, ASRIntentConflict, ASRRevisionConflict, apply_completed, digest
from .material_authority import canonical
from .service_host import ServiceRejected, ServiceUnavailable

def _observe_webm_original(raw, ref):
    """Independently re-decode the registered original; no provider assertions."""
    import io
    import av
    if ref.kind != 'original' or ref.mime != 'audio/webm' or hashlib.sha256(raw).hexdigest() != ref.sha256:
        raise PermissionError('webm_original_mismatch')
    pcm_hash = hashlib.sha256()
    frames = 0
    with av.open(io.BytesIO(raw), mode='r') as container:
        streams = list(container.streams)
        if (len(streams) != 1 or streams[0].type != 'audio' or streams[0].codec_context.name != 'opus'
                or not {'matroska', 'webm'}.intersection(container.format.name.split(','))):
            raise PermissionError('webm_opus_required')
        convert = av.AudioResampler(format='s16', layout='mono', rate=16000)
        for frame in container.decode(streams[0]):
            for output in convert.resample(frame):
                frames += output.samples
                pcm_hash.update(output.to_ndarray().tobytes())
        for output in convert.resample(None):
            frames += output.samples
            pcm_hash.update(output.to_ndarray().tobytes())
    if frames < 1:
        raise PermissionError('empty_webm')
    return dict(version='local-decoded-audio/1', original_sha256=ref.sha256,
        original_mime='audio/webm', decoder='pyav', decoder_version=av.__version__,
        sample_rate=16000, channels=1, format='s16', samples=frames,
        decoded_sha256=pcm_hash.hexdigest(), total_frames=frames, source_sha256=ref.sha256)


class ASRCompletion:
    def __init__(self, store, bindings, *, broker_socket=None, mm_root=None, mm_control_root=None, delegated_only=False):
        if bindings.fence is not store.notification_fence or bindings.material_authority.effect_fence is not store.notification_fence:
            raise ValueError('asr_completion_binding_mismatch')
        if type(delegated_only) is not bool: raise ValueError('invalid_delegated_mode')
        self.store,self.bindings=store,bindings
        if delegated_only:
            if any(x is not None for x in (broker_socket,mm_root,mm_control_root)):
                raise ValueError('delegated_paths_not_allowed')
            self.broker=self.jobs=self.store_id=None
            return
        path=Path(broker_socket)
        if not path.is_absolute() or path.resolve()!=path: raise ValueError('invalid_broker_socket')
        self.store,self.bindings,self.broker=store,bindings,BrokerClient(str(path),timeout=2)
        self.jobs=MMJobStore(mm_root,control_root=mm_control_root)
        self.store_id=self.jobs.guard._head()['store_id']

    def call(self, request):
        if (not isinstance(request,dict) or set(request)!={'handle','transcript_id','expected_revision'}
                or not isinstance(request['handle'],str) or len(request['handle'])!=64
                or not isinstance(request['transcript_id'],str) or not request['transcript_id'].strip()
                or request['transcript_id']!=request['transcript_id'].strip()
                or type(request['expected_revision']) is not int or request['expected_revision']<0):
            raise ServiceRejected('asr_completion_invalid')
        try:
            lookup=self.broker.call_sync('native_extraction_completion_lookup',{'handle':request['handle']},{})
            prep,binding,proc,material,ref,attempt,selector,origin_hash=self._admission(request,lookup['data'])
            self._preflight(selector,request,binding,material,prep,proc)
            with self.jobs.operation(attempt_id=attempt,kind='resume') as op:
                if op.store_id!=self.store_id: raise PermissionError('store_identity_changed')
                saved=self.jobs.load(attempt)
                if saved is None: raise PermissionError('asr_attempt_missing')
                archived_task=saved[0].task_ref
                if prep.get('action','dispatch')!='resume' and archived_task!=binding['task']:
                    raise PermissionError('source_task_mismatch')
                with self.jobs.guard.publication(op.store_epoch):
                    with self.bindings.session_context(selector) as held:
                        if held is None: raise PermissionError('native_source_unavailable')
                        source,identity=held
                        entry=self.bindings._entries.get(selector)
                        if entry is None or entry[0]!=binding: raise PermissionError('native_binding_changed')
                        authority=self.bindings.material_authority
                        policy=CurrentPolicyProjection(source,identity,Policy,lambda:datetime.now(timezone.utc))
                        self._check_authority(authority,policy,request,binding,material,prep,proc)
                        registry=MaterialRegistry(self.jobs.guard.root,binding['owner'],canonical_reads=True,recovery_guard=self.jobs.guard)
                        def check():
                            self.jobs.guard.assert_epoch(op.store_epoch,ready=True)
                            self._check_authority(authority,policy,request,binding,material,prep,proc)
                            current,current_cov=self._archive(registry,ref,op,attempt,archived_task,proc,prep.get('action','dispatch')=='resume',origin_hash)
                            if current.to_dict()!=raw.to_dict() or current_cov!=coverage:raise PermissionError('archive_changed')
                            self._check_authority(authority,policy,request,binding,material,prep,proc)
                        raw,coverage=self._archive(registry,ref,op,attempt,archived_task,proc,prep.get('action','dispatch')=='resume',origin_hash)
                        input_info=coverage['input'];frames=input_info.get('total_frames',input_info.get('frame_count'));rate=input_info['sample_rate']
                        @contextmanager
                        def scope(_):
                            check()
                            yield dict(store_id=op.store_id,attempt_id=attempt,task_ref=archived_task,domain=identity.customer,
                                transcript_id=request['transcript_id'],expected_revision=request['expected_revision'],original=material,
                                archived_result=raw,completion_sha256=coverage['completion_sha256'],complete_original_timeline=True,
                                original_audio_bounds=dict(total_frames=frames,sample_rate=rate),check=check)
                        return apply_completed(self.store,scope,selector)
        except ASRIntentConflict: return {'outcome':'conflict'}
        except ASRAudioBoundsError: return {'outcome':'invalid_audio_bounds'}
        except ASRRevisionConflict: return {'outcome':'revision_conflict'}
        except (PermissionError,ValueError,KeyError,TypeError) as exc:raise ServiceRejected('current_asr_authority_required') from exc
        except Exception as exc:raise ServiceUnavailable('asr_completion_unavailable') from exc

    def call_delegated(self, request, *, view, check, completion_lookup):
        """Host-only: held, verified FD view; caller owns check until return."""
        if self.jobs is not None or self.broker is not None:
            raise ServiceUnavailable('delegated_mode_required')
        if (not isinstance(request,dict) or set(request)!={'handle','transcript_id','expected_revision'}
                or not isinstance(request['handle'],str) or len(request['handle'])!=64
                or not isinstance(request['transcript_id'],str) or not request['transcript_id'].strip()
                or request['transcript_id']!=request['transcript_id'].strip()
                or type(request['expected_revision']) is not int or request['expected_revision']<0):
            raise ServiceRejected('asr_completion_invalid')
        try:
            if not callable(check) or not callable(completion_lookup):raise PermissionError('host_capability_required')
            lookup=completion_lookup(request['handle'])
            prep,binding,proc,material,ref,attempt,selector,origin_hash=self._admission(request,lookup)
            self._preflight(selector,request,binding,material,prep,proc)
            keys={'store_id','store_epoch','attempt_id','task_ref','target','original','archived_result','frame_count','sample_rate','provider_job_id','job','metadata','input_coverage'}
            if not isinstance(view,dict) or set(view)!=keys or check()!=view:raise PermissionError('invalid_guard_view')
            initial=deepcopy(view);job=ProviderJob.from_dict(initial['job']);job.validate();meta=initial['metadata'];coverage=initial['input_coverage']
            if (initial['store_epoch']!=proc['store_epoch'] or initial['attempt_id']!=attempt
                    or initial['target']!=request['transcript_id'] or initial['original']!=material
                    or initial['task_ref']!=job.task_ref or not isinstance(initial['store_id'],str) or not initial['store_id']
                    or type(initial['frame_count']) is not int or initial['frame_count']<1
                    or type(initial['sample_rate']) is not int or initial['sample_rate']<1
                    or initial['provider_job_id']!=job.provider_job_id):raise PermissionError('guard_binding_mismatch')
            if prep.get('action','dispatch')!='resume' and job.task_ref!=binding['task']:raise PermissionError('source_task_mismatch')
            self._validate_origin(meta,proc,job.task_ref,prep.get('action','dispatch')=='resume',origin_hash)
            name='result-'+hashlib.sha256(attempt.encode()).hexdigest()+'.json'
            if (job.attempt_id!=attempt or job.state!='succeeded' or meta.get('phase')!='archived'
                    or meta.get('material_ref')!=material or meta.get('source_material_ref') is not None
                    or job.artifact_refs!=('blob:'+name,) or meta.get('gaps')
                    or digest(initial['archived_result'])!=digest(meta['result']) or meta.get('input_coverage')!=coverage):
                raise PermissionError('completion_not_archived')
            inp=coverage['input'];frames=inp.get('total_frames',inp.get('frame_count'));rate=inp['sample_rate']
            if (frames!=initial['frame_count'] or rate!=initial['sample_rate'] or coverage.get('original')!=material
                    or coverage.get('store_id')!=initial['store_id'] or coverage.get('attempt')!=attempt
                    or coverage.get('task_ref')!=job.task_ref or coverage.get('completion_sha256')!=digest(initial['archived_result'])
                    or coverage.get('provider_binding_sha256')!=meta.get('binding_fingerprint')
                    or coverage.get('version') not in ('host-wav-coverage/1','filetrans-input/1')
                    or (coverage.get('version')=='filetrans-input/1' and
                        (coverage.get('provider_job_id')!=job.provider_job_id or not job.provider_job_id or
                         meta.get('filetrans_input')!={k:v for k,v in coverage.items() if k!='completion_sha256'}))):
                raise PermissionError('coverage_changed')
            raw=CapabilityResult('ok',dict(job=job.to_dict(),provider_result=initial['archived_result'],track_ids=meta['track_ids']),job.artifact_refs,(),job.usage_refs,attempt)
            with self.bindings.session_context(selector) as held:
                if held is None:raise PermissionError('native_source_unavailable')
                source,identity=held
                entry=self.bindings._entries.get(selector)
                if entry is None or entry[0]!=binding:raise PermissionError('native_binding_changed')
                authority=self.bindings.material_authority
                policy=CurrentPolicyProjection(source,identity,Policy,lambda:datetime.now(timezone.utc))
                def current():
                    self._check_authority(authority,policy,request,binding,material,prep,proc)
                    if check()!=initial:raise PermissionError('archive_changed')
                    self._check_authority(authority,policy,request,binding,material,prep,proc)
                @contextmanager
                def scope(_):
                    current()
                    yield dict(store_id=initial['store_id'],attempt_id=attempt,task_ref=job.task_ref,domain=identity.customer,
                        transcript_id=request['transcript_id'],expected_revision=request['expected_revision'],original=material,
                        archived_result=raw,completion_sha256=coverage['completion_sha256'],complete_original_timeline=True,
                        original_audio_bounds=dict(total_frames=frames,sample_rate=rate),check=current)
                return apply_completed(self.store,scope,selector)
        except ASRIntentConflict:return {'outcome':'conflict'}
        except ASRAudioBoundsError:return {'outcome':'invalid_audio_bounds'}
        except ASRRevisionConflict:return {'outcome':'revision_conflict'}
        except (PermissionError,ValueError,KeyError,TypeError) as exc:raise ServiceRejected('current_asr_authority_required') from exc
        except Exception as exc:raise ServiceUnavailable('asr_completion_unavailable') from exc

    def _preflight(self,selector,request,binding,material,prep,proc):
        # Opaque handle lookup is needed to resolve the trusted selector. Gate
        # before archive/job/view reads, without extending a lease across RPC.
        with self.bindings.session_context(selector) as held:
            if held is None:raise PermissionError('native_source_unavailable')
            source,identity=held
            entry=self.bindings._entries.get(selector)
            if entry is None or entry[0]!=binding:raise PermissionError('native_binding_changed')
            policy=CurrentPolicyProjection(source,identity,Policy,lambda:datetime.now(timezone.utc))
            self._check_authority(self.bindings.material_authority,policy,request,binding,material,prep,proc)

    @staticmethod
    def _admission(request, lookup):
        from adapters.multimodal.service import arguments_sha256
        if not isinstance(lookup,dict) or set(lookup)!={'preparation','arguments'}:raise PermissionError('invalid_lookup')
        prep=lookup['preparation'];admitted=lookup['arguments']
        binding=prep['source_binding'];proc=prep['processing_binding'];material=prep['material']
        if (set(admitted)!={'material_ref','options'} or admitted['material_ref']!=material
                or not isinstance(admitted['options'],dict) or arguments_sha256(admitted)!=proc.get('arguments_sha256')):
            raise PermissionError('processing_arguments_mismatch')
        target=admitted['options'].get('_transcript_target')
        if (not isinstance(target,dict) or set(target)!={'mode','transcript_id','expected_revision'}
                or target['mode'] not in ('new','existing') or target['transcript_id']!=request['transcript_id']
                or type(target['expected_revision']) is not int or target['expected_revision']!=request['expected_revision']
                or (target['mode']=='new' and target['expected_revision']!=0)
                or (target['mode']=='existing' and target['expected_revision']<1)):
            raise PermissionError('approved_transcript_target_required')
        origin_arguments=deepcopy(admitted);origin_arguments['options'].pop('job_ref',None)
        origin_hash=arguments_sha256(origin_arguments)
        if (proc['principal']['task']!=binding['task'] or proc['material_ref']!=material
                or proc['operation']!='transcribe_audio' or prep.get('action','dispatch') not in ('dispatch','resume')):
            raise PermissionError('binding_mismatch')
        ref=MaterialRef.from_dict(material);ref.validate()
        return prep,binding,proc,material,ref,proc['attempt_id'],binding['selector'],origin_hash

    @staticmethod
    def _check_authority(authority,policy,request,binding,material,prep,proc):
        from deploy.mimi_cli.invocation_authority import meeting_operation_allowed
        if not meeting_operation_allowed(policy,'asr_archive_commit'):
            raise PermissionError('meeting_archive_operation_required')
        if not policy('transcript',request['transcript_id'],'write'):raise PermissionError('transcript_write_required')
        read_ok=False
        for token,row in tuple(authority.tickets.items()):
            if row['binding']==binding and row['material']==canonical(material) and row['action']=='read':
                read_ok=authority.call('check',dict(ticket=token,binding=binding,material=material,action='read'),None)=={'allowed':True}
                if read_ok:break
        if not read_ok:raise PermissionError('current_material_read_required')
        query=dict(ticket=prep['processing_ticket'],binding=proc,action='release')
        if authority.call('processing_release',query,None)!={'allowed':True}:raise PermissionError('current_processing_required')

    @staticmethod
    def _validate_origin(meta,processing_binding,task,allow_rebind,origin_hash):
        origin=meta.get('processing_binding')
        if (not isinstance(origin,dict) or set(origin)!=set(processing_binding) or origin.get('arguments_sha256')!=origin_hash):
            raise PermissionError('processing_origin_mismatch')
        old_identity=deepcopy({k:v for k,v in origin.items() if k not in ('store_epoch','arguments_sha256')})
        new_identity=deepcopy({k:v for k,v in processing_binding.items() if k not in ('store_epoch','arguments_sha256')})
        if old_identity!=new_identity and allow_rebind:
            old_principal=old_identity.get('principal');new_principal=new_identity.get('principal')
            if not isinstance(old_principal,dict) or not isinstance(new_principal,dict):raise PermissionError('processing_origin_mismatch')
            old_task=old_principal.pop('task',None);new_task=new_principal.pop('task',None)
            if old_task!=task or not isinstance(new_task,str) or not new_task:raise PermissionError('processing_origin_mismatch')
        if old_identity!=new_identity:raise PermissionError('processing_origin_mismatch')

    def _archive(self,registry,ref,op,attempt,task,processing_binding,allow_rebind,origin_hash):
        row=self.jobs.load(attempt)
        if row is None:raise PermissionError('asr_attempt_missing')
        job,meta=row; original=ref.to_dict()
        self._validate_origin(meta,processing_binding,task,allow_rebind,origin_hash)
        if (job.attempt_id!=attempt or job.task_ref!=task or job.state!='succeeded' or meta.get('phase')!='archived'
                or meta.get('material_ref')!=original or meta.get('source_material_ref') is not None
                or len(job.artifact_refs)!=1 or meta.get('gaps')):raise PermissionError('completion_not_archived')
        name='result-'+hashlib.sha256(attempt.encode()).hexdigest()+'.json'
        if job.artifact_refs!=('blob:'+name,):raise PermissionError('archive_ref_mismatch')
        content=read_json(Path(self.jobs.guard.root)/name)
        if digest(content)!=digest(meta['result']):raise PermissionError('archive_content_mismatch')
        coverage=meta.get('input_coverage');data=registry.content(ref)
        if not isinstance(coverage,dict):raise PermissionError('coverage_unavailable')
        version=coverage.get('version')
        if version=='host-wav-coverage/1':
            observed=wav_input(data,ref)
            expected=dict(version=version,store_id=op.store_id,attempt=attempt,task_ref=task,original=original,
                provider_binding_sha256=meta.get('binding_fingerprint'),input=observed,
                parts=[dict(start_frame=0,end_frame=observed['total_frames'],input_sha256=observed['source_sha256'])],completion_sha256=digest(content))
        elif version=='local-webm-opus-coverage/1':
            if job.provider != 'local-whisper':raise PermissionError('local_provider_required')
            observed=_observe_webm_original(data,ref)
            expected=dict(version=version,store_id=op.store_id,attempt=attempt,task_ref=task,original=original,
                provider_binding_sha256=meta.get('binding_fingerprint'),input=observed,
                parts=[dict(start_frame=0,end_frame=observed['total_frames'],input_sha256=observed['source_sha256'])],completion_sha256=digest(content))
        elif version=='filetrans-input/1':
            observed=wav_observation(data,ref)
            expected=dict(version=version,store_id=op.store_id,attempt=attempt,task_ref=task,original=original,
                provider_binding_sha256=meta.get('binding_fingerprint'),provider_job_id=job.provider_job_id,input=observed,
                parts=[dict(start_frame=0,end_frame=observed['frame_count'],input_sha256=observed['source_sha256'])],completion_sha256=digest(content))
            if not job.provider_job_id or meta.get('filetrans_input')!={k:v for k,v in expected.items() if k!='completion_sha256'}:raise PermissionError('filetrans_proof_invalid')
        else:raise PermissionError('coverage_version_invalid')
        if coverage!=expected:raise PermissionError('coverage_changed')
        return CapabilityResult('ok',dict(job=job.to_dict(),provider_result=content,track_ids=meta['track_ids']),job.artifact_refs,(),job.usage_refs,attempt),coverage
