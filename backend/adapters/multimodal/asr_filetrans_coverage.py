"""Private single-WAV filetrans candidate; host ports, not public API."""
from copy import deepcopy
import hashlib
import io
import json
import wave

from adapters.multimodal.jobs import JobRunner, _fingerprint
from adapters.multimodal.job_store import ProcessingClient, ProcessingJobStore
from adapters.multimodal.production import MaterialRegistry
from adapters.multimodal.providers.bailian import BailianClient, BailianError


class Unavailable(Exception): pass


def wav_observation(raw, ref):
    if ref.kind!='original' or ref.mime!='audio/wav' or hashlib.sha256(raw).hexdigest()!=ref.sha256:
        raise Unavailable('source_mismatch')
    try:
        with wave.open(io.BytesIO(raw),'rb') as f:
            rate,frames,channels,width=f.getframerate(),f.getnframes(),f.getnchannels(),f.getsampwidth()
            if f.getcomptype()!='NONE' or rate<1 or frames<1 or channels<1 or width not in (1,2,3,4):
                raise Unavailable('wav_unsupported')
            remaining=frames
            while remaining:
                n=min(remaining,65536//(channels*width) or 1)
                if len(f.readframes(n)) != n*channels*width: raise Unavailable('wav_truncated')
                remaining-=n
    except (ValueError,EOFError,wave.Error) as exc: raise Unavailable('wav_invalid') from exc
    return dict(source_sha256=ref.sha256,frame_count=frames,sample_rate=rate,channels=channels,sample_width=width)


def canonical_digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',', ':'),ensure_ascii=False,allow_nan=False).encode()).hexdigest()


class ObservedBailian(BailianClient):
    """Calls unchanged Bailian implementation and saves only acknowledged bindings."""
    def __init__(self,binding,transport,secret_reader,usage_sink,store,registry):
        if type(store) is not ProcessingJobStore or type(registry) is not MaterialRegistry or getattr(registry.state,'guard',None) is not store._raw.guard:
            raise Unavailable('trusted_ports_required')
        super().__init__(binding,transport,secret_reader,usage_sink)
        self.store,self.registry=store,registry
        self._uploaded=None
        self._duration=None

    def upload_temporary(self,source,binding):
        if not isinstance(source,dict) or source.get('mime')!='audio/wav' or not isinstance(source.get('content'),bytes):
            raise BailianError('coverage_input_unavailable','needs_authorization')
        try: observation=wav_observation(source['content'],self.store.material_ref)
        except Unavailable: raise BailianError('coverage_input_unavailable','needs_authorization') from None
        if self._duration != observation['frame_count']/observation['sample_rate']:
            raise BailianError('coverage_duration_mismatch','needs_authorization')
        location=super().upload_temporary(source,binding)
        self._uploaded=observation
        return location

    def submit(self,task,binding):
        self._uploaded=None
        self._duration=task.get('audio_seconds')
        try:
            response=super().submit(task,binding)
            output=response.get('output')
            remote=output.get('task_id') if isinstance(output,dict) else None
            if self._uploaded is None or not isinstance(remote,str) or not remote.strip():
                return response
            store=self.store
            store.check_provider('dispatch')
            job,meta=store.load(store.attempt_id)
            observation=dict(version='filetrans-input/1',store_id=store._op.store_id,attempt=job.attempt_id,
                task_ref=job.task_ref,original=store.material_ref.to_dict(),provider_binding_sha256=_fingerprint(binding),
                provider_job_id=remote,input=self._uploaded,
                parts=[dict(start_frame=0,end_frame=self._uploaded['frame_count'],input_sha256=self._uploaded['source_sha256'])])
            if meta.get('filetrans_input') not in (None,observation):
                raise Unavailable('input_binding_changed')
            store.save(job,dict(meta,filetrans_input=observation))
            return response
        except Unavailable:
            raise BailianError('coverage_record_unknown','unknown',ambiguous=True,sent=True) from None
        except BailianError: raise
        except Exception:
            raise BailianError('coverage_record_unknown','unknown',ambiguous=True,sent=True) from None
        finally: self._uploaded=None;self._duration=None


class FiletransRunner(JobRunner):
    def __init__(self,client,store,artifact_sink,registry):
        if (type(store) is not ProcessingJobStore or type(client) is not ProcessingClient or client._store is not store
                or type(client._client) is not ObservedBailian or client._client.store is not store
                or client._client.registry is not registry or getattr(artifact_sink,'__self__',None) is not store._raw):
            raise Unavailable('trusted_ports_required')
        super().__init__(client,store,artifact_sink);self.registry=registry

    def _start(self,task,binding,*,material_ref,track_ids,asynchronous=False,max_result_bytes=8*1024*1024):
        if not asynchronous or material_ref!=self.store.material_ref or track_ids!=[0] or task.get('source_material_ref') is not None or task.get('model_id')!='qwen3-asr-flash-filetrans':
            raise Unavailable('original_wav_filetrans_required')
        if not callable(task.get('upload_source')) or task.get('payload',{}).get('input') != {}:
            raise Unavailable('unattested_url_denied')
        self.store._check('dispatch')
        self.store._ctx['material_read_guard'].check(material_ref)
        frozen=dict(task)
        # Never accept a caller-supplied upload callback or URL as evidence.
        frozen['upload_source']=lambda:self.registry.audio_upload(material_ref,0)
        return super()._start(frozen,binding,material_ref=material_ref,track_ids=track_ids,
            asynchronous=True,max_result_bytes=max_result_bytes)

    def _save(self,job,meta):
        prior=self.store.load(job.attempt_id)
        if prior is not None and 'filetrans_input' in prior[1]:
            frozen=prior[1]['filetrans_input']
            if 'filetrans_input' in meta and meta['filetrans_input']!=frozen: raise Unavailable('input_binding_changed')
            meta['filetrans_input']=deepcopy(frozen)
        return super()._save(job,meta)

    def _archive(self,job,meta,content):
        obs=meta.get('filetrans_input')
        if obs is None: return super()._archive(job,meta,content)
        if (job.state!='succeeded' or job.provider_job_id!=obs['provider_job_id'] or job.attempt_id!=obs['attempt']
                or job.task_ref!=obs['task_ref'] or meta.get('material_ref')!=obs['original']
                or meta.get('binding_fingerprint')!=obs['provider_binding_sha256']):
            raise Unavailable('archive_binding_mismatch')
        try: result=json.loads(content); result_digest=canonical_digest(result)
        except (ValueError,TypeError): raise Unavailable('archive_result_invalid') from None
        meta['input_coverage']=dict(obs,completion_sha256=result_digest)
        return super()._archive(job,meta,content)
