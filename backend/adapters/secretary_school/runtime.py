"""Explicit school composition inside the existing Core single-writer process.

No worker socket credentials or selectable scopes leave this broker. P2 provider
and usage dependencies are host-owned. MCP only validates and forwards signed
calls; legacy build_bridge remains intentionally unwired.
"""
import asyncio
import base64
import hashlib
from pathlib import Path
import tempfile
import threading

from adapters.intelligence import ExecutionContext
from adapters.intelligence.ports import make_port
from assisthub_core.learning.service import LearningService
from .mcp_server import Bridge, TOOLS, MOODLE_TOOLS, _validate
from .reader import read_book, ReaderError
from .service import SchoolService
from .turn_auth import MAX_UPLOAD


def refused():
    return {'status':'failed','data':None,'error':'学习入口认证或参数校验失败。'}


class SchoolBroker:
    def __init__(self, store, verifier, *, provider_env, spool_dir, transport=None, release=None, moodle=None, student=None, material_host_socket=None, student_inputs=None, student_manual=None, student_document=None, native_authority=None, extraction_capability=None, native_signer=None):
        self.store, self.verifier = store, verifier
        self.provider_env, self.spool_dir, self.transport = provider_env, spool_dir, transport
        self.learning = LearningService(store, verifier.owner)
        self.release = release
        self.moodle = moodle
        self.student = student
        self.student_inputs = student_inputs
        self.student_manual, self.student_document = student_manual, student_document
        self.native_authority = native_authority
        self.material_host_socket = material_host_socket
        self.extraction_capability = extraction_capability
        self.native_signer = native_signer
        self._tokens = {}; self._lock = threading.Lock()
        self._slots = threading.BoundedSemaphore(2)

    def cancel(self, enrollment_id=None):
        with self._lock:
            for token, eid in self._tokens.items():
                if enrollment_id is None or eid == enrollment_id:
                    token.set()

    def _enroll(self, event):
        text=event['text']
        if not (text.startswith(('/school enroll ', '把这本书给你学：')) or
                text in ('把这本书给你学','按这本手册慢慢学秘书工作','这本以后作为你的秘书训练材料')):
            raise ValueError('explicit_authorization_required')
        upload=event.get('upload')
        if not upload:
            raise ValueError('current_upload_required')
        raw=base64.b64decode(upload['content_b64'],validate=True)
        if not 0 < len(raw) <= MAX_UPLOAD:
            raise ValueError('upload_limit')
        with tempfile.TemporaryDirectory(prefix='school-reader-') as directory:
            path=Path(directory)/('book'+upload['suffix']); path.write_bytes(raw); path.chmod(0o600)
            book=read_book(path)
        artifact='upload:'+hashlib.sha256(raw).hexdigest()
        # A converter change gets a distinct host cache identity and needs this
        # explicit upload grant; old manifests/progress remain immutable.
        if book.cache_variant: artifact+=':'+book.cache_variant
        self.learning.register_artifact(artifact,book.revision,'用户上传训练材料','',book.units)
        return self.learning.trusted_enrollment(sender=event['sender'],profile=event['profile'],
            event_id=event['event_id'],text=text,artifact_ref=artifact)

    def runner(self, domain, scope, token):
        return make_port(domain, context=ExecutionContext(self.verifier.owner,'secretary-school',scope,cancel_token=token),
            env=self.provider_env, submit_usage=self.store.record_usage, spool_dir=self.spool_dir,
            **({'transport':self.transport} if self.transport is not None else {}))

    async def draft_candidate(self, enrollment_id, instruction):
        """Host-only draft port; approval and arbitrary source/path fields absent."""
        from assisthub_core.skills_release.runtime import LearningRecords
        from .skills import ExecutionRequest, candidate
        from uuid import uuid4
        records=LearningRecords(self.store,self.verifier.owner).for_enrollment(enrollment_id,limit=3)
        active={ref:value for ref,value in records.items() if value['active'] and value['verified']}
        if not active or not isinstance(instruction,str) or not 0<len(instruction)<=2000:
            return refused()
        string={'type':'string'}
        fields=('skill_id','trigger','inputs','procedure','outputs','stop_rules','applicability','counterexample')
        schema={'type':'object','properties':{name:string for name in fields},'required':list(fields)+['required_tools','provenance'],'additionalProperties':False}
        for name in ('required_tools','provenance'):
            schema['properties'][name]={'type':'array','items':string}
        payload={'instruction':instruction,'reading_records':active,'allowed_provenance':list(active)}
        from .turn_auth import canonical
        if len(canonical(payload))>64*1024:return refused()
        request=ExecutionRequest(uuid4().hex,enrollment_id,'skill_draft','cheap_semantic',
            payload,tuple(active),schema,
            {'max_model_calls':2,'max_web_calls':0,'max_local_calls':0,'max_output_tokens':4096,'timeout_seconds':60})
        token=threading.Event()
        if not self._slots.acquire(blocking=False):
            return {'status':'unknown','data':None,'error':'school_execution_busy'}
        with self._lock:self._tokens[token]=enrollment_id
        try:
            port=self.runner('skill_draft',enrollment_id,token)
            result=await port.execute_async(request)
            if result.status!='ok':return {'status':result.status,'data':None,'unknowns':list(result.unknowns)}
            draft=candidate(result.payload)
            if not set(draft['document']['provenance'])<=set(active):return refused()
            current=LearningRecords(self.store,self.verifier.owner).read(tuple(active))
            if token.is_set() or any(not current.get(ref,{}).get('active') for ref in active):return refused()
            return {'status':'ok','data':draft,'usage_refs':list(result.usage_refs or ())}
        finally:
            with self._lock:self._tokens.pop(token,None)
            self._slots.release()


    async def host_command(self, name, args, credential, event):
        from .school_commands import parse_command
        if parse_command(event['text'])!=(name,args) or self.release is None:
            return refused()
        if name=='draft_school_skill':
            result=await self.draft_candidate(**args)
            if result['status']!='ok':return result
            result['data']=self.release.save(result['data']['document'])
            return result
        if name=='stage_school_skill':
            action=self.release.stage(**args,now=self.learning.clock())
            return {'status':'ok','data':action}
        if name=='confirm_school_release':
            # Verify action/hash BEFORE approval. The confirmation port separately
            # validates the same gateway credential, without consuming twice.
            with self.store._lock:
                from assisthub_core import actions
                action=actions._row(self.store.conn,args['action_id'])
            if action is None or action['body_hash']!=args['binding_hash']:return refused()
            self.release.approve(args['action_id'],credential,self.learning.clock())
            return self.release.execute(args['action_id'],self.learning.clock())
        return refused()


    async def _processing_call(self, name, args, credential):
        """Forward the frozen inner proof to Core; never issue authority here."""
        from assisthub_core.core_protocol import CoreClient, CoreError, CoreUnavailable
        if credential != {} or not isinstance(args, dict):
            return refused()
        if name == 'processing_begin':
            if (set(args) != {'envelope','binding'} or not isinstance(args['binding'],dict) or
                    not isinstance(args['envelope'],dict) or
                    set(args['envelope']) != {'payload','credential'} or
                    not isinstance(args['envelope']['payload'],dict) or
                    not isinstance(args['envelope']['credential'],dict) or
                    not args['envelope']['credential']):
                return refused()
        elif (set(args) != {'ticket','binding','action'} or not isinstance(args['binding'],dict) or
                not isinstance(args['ticket'],str) or not args['ticket'].strip() or
                args['action'] not in ('dispatch','resume','release') or
                name == 'processing_release' and args['action'] != 'release'):
            return refused()
        if self.material_host_socket is None:
            return {'status':'unavailable','data':None,'error':'processing_authority_unconfigured'}
        try:
            # Keep processing_* intact inside the existing private service. Core
            # verifies purpose=processing_issue, native consent and current ticket.
            result = await asyncio.to_thread(CoreClient(self.material_host_socket,timeout=2).material_authority,
                name,args)
        except CoreError as exc:
            state = 'needs_authorization' if exc.code in ('SERVICE_REJECTED','BAD_REQUEST') else 'unavailable'
            return {'status':state,'data':None,'error':'current_processing_authority_required'}
        except (CoreUnavailable, ValueError, TypeError, KeyError, OSError):
            # Unknown transport/result outcomes never trigger a second begin.
            return {'status':'unavailable','data':None,'error':'processing_authority_unavailable'}
        if name == 'processing_begin':
            payload=args['envelope']['payload']
            actions=result.get('allowed_actions') if isinstance(result,dict) else None
            requested=payload.get('allowed_actions')
            if (not isinstance(result,dict) or set(result) != {'ticket','binding','allowed_actions'} or
                    not isinstance(result['ticket'],str) or not result['ticket'].strip() or
                    result['binding'] != args['binding'] or not isinstance(actions,list) or
                    not isinstance(requested,list) or
                    any(action not in ('dispatch','resume','release') or action not in requested for action in actions) or
                    len(set(actions)) != len(actions)):
                return {'status':'unavailable','data':None,'error':'invalid_processing_authority_response'}
        elif not isinstance(result,dict) or set(result) != {'allowed'} or type(result['allowed']) is not bool:
            return {'status':'unavailable','data':None,'error':'invalid_processing_authority_response'}
        elif result['allowed'] is not True:
            return {'status':'needs_authorization','data':None,'error':'current_processing_authority_required'}
        return {'status':'ok','data':result}

    async def _derived_register(self, args, credential):
        """A host-registered extractor attests its current output, not caller metadata.

        The capability provider is installed by trusted host composition and must
        check its live extraction operation before signing the exact payload.
        Possession of read/processing tickets or a broker socket is insufficient.
        """
        from assisthub_core.core_protocol import CoreClient, CoreError, CoreUnavailable
        if (credential != {} or not isinstance(args, dict) or
                set(args) != {'capability', 'original_query', 'processing_query', 'relation'} or
                not isinstance(args['capability'], str) or not args['capability'].strip() or
                any(not isinstance(args[k], dict) for k in ('original_query', 'processing_query', 'relation'))):
            return refused()
        if self.extraction_capability is None or self.material_host_socket is None:
            return {'status':'unavailable','data':None,'error':'derived_authority_unconfigured'}
        payload = {k:args[k] for k in ('original_query', 'processing_query', 'relation')}
        try:
            packet = self.extraction_capability.attest(args['capability'], payload)
            signed_payload = dict(capability=args['capability'], **payload)
            if not isinstance(packet, dict) or set(packet) != {'payload','credential'} or packet['payload'] != signed_payload:
                raise PermissionError('extractor_attestation_mismatch')
            self.verifier.verify(packet['credential'], 'material_derived_register', signed_payload, consume=False)
            result = await asyncio.to_thread(CoreClient(self.material_host_socket,timeout=2).material_authority,
                                             'derived_register', packet)
            if result != {'registered': True}:
                return {'status':'unavailable','data':None,'error':'invalid_derived_authority_response'}
            return {'status':'ok','data':result}
        except (PermissionError, ValueError, TypeError, KeyError, CoreError):
            return {'status':'needs_authorization','data':None,'error':'current_extraction_authority_required'}
        except (CoreUnavailable, OSError):
            return {'status':'unavailable','data':None,'error':'derived_authority_unavailable'}

    async def call(self, name, args, credential):
        if name == 'material_derived_register':
            return await self._derived_register(args, credential)
        if name == 'material_derived_check':
            from assisthub_core.core_protocol import CoreClient, CoreError, CoreUnavailable
            if (credential != {} or not isinstance(args, dict) or
                    set(args) != {'original_query', 'processing_query', 'relation', 'action'} or
                    args['action'] not in ('dispatch', 'resume', 'release') or
                    any(not isinstance(args[k], dict) for k in ('original_query', 'processing_query', 'relation'))):
                return refused()
            if self.material_host_socket is None:
                return {'status':'unavailable','data':None,'error':'derived_authority_unconfigured'}
            try:
                result = await asyncio.to_thread(CoreClient(self.material_host_socket, timeout=2).material_authority,
                                                 'derived_check', args)
                if result != {'allowed': True}:
                    return {'status':'needs_authorization','data':None,'error':'current_derived_authority_required'}
                return {'status':'ok','data':result}
            except CoreError as exc:
                state = 'unavailable' if exc.code == 'SERVICE_UNAVAILABLE' else 'needs_authorization'
                return {'status':state,'data':None,'error':'current_derived_authority_required'}
            except (CoreUnavailable, OSError, ValueError, TypeError, KeyError):
                return {'status':'unavailable','data':None,'error':'derived_authority_unavailable'}
        if name in ('processing_begin','processing_check','processing_release'):
            return await self._processing_call(name,args,credential)
        if name in ('material_begin','material_check','material_release'):
            from assisthub_core.core_protocol import CoreClient, CoreError, CoreUnavailable
            if self.material_host_socket is None:
                return {'status':'unavailable','data':None,'error':'material_authority_unconfigured'}
            try:
                result = await asyncio.to_thread(CoreClient(self.material_host_socket,timeout=2).material_authority,
                    name.removeprefix('material_'),args)
                return {'status':'ok','data':result}
            except CoreUnavailable:
                return {'status':'unavailable','data':None,'error':'material_authority_unavailable'}
            except CoreError as exc:
                state = 'unavailable' if exc.code == 'SERVICE_UNAVAILABLE' else 'needs_authorization'
                return {'status':state,'data':None,'error':'current_material_authority_required'}
        executing_host=False
        try:
            event=self.verifier.verify(credential,name,args)
            from .school_commands import STUDENT_COMMANDS, STUDENT_INPUT_COMMANDS, parse_command
            if name in ('import_student_manual','import_student_document'):
                if parse_command(event['text']) != (name,args): return refused()
                if self.native_authority is not None:
                    return await asyncio.to_thread(self.native_authority.invoke, name, args, credential, event)
                consumer = self.student_manual if name=='import_student_manual' else self.student_document
                if consumer is None: return refused()
                return await asyncio.to_thread(consumer, name, args, credential, event)
            if name in STUDENT_INPUT_COMMANDS:
                if parse_command(event['text']) != (name,args): return refused()
                if self.student_inputs is None:
                    return {'status':'unavailable','data':None,'gaps':['student_inputs_unconfigured']}
                return await asyncio.to_thread(self.student_inputs.call, name, args, credential, event)
            if name in STUDENT_COMMANDS:
                if parse_command(event['text']) != (name,args): return refused()
                if self.student is None:
                    return {'applied':False, 'status':'unavailable', 'reason':'student_pack_unconfigured'}
                return await asyncio.to_thread(self.student.call, name, args, credential, event)
            if name in ('draft_school_skill','stage_school_skill','confirm_school_release'):
                from .school_commands import parse_command
                if parse_command(event['text'])!=(name,args):return refused()
                executing_host=True
                return await self.host_command(name,args,credential,event)
            if name=='cancel_school_turn':
                if args or event['text'].strip()!='/stop': raise ValueError('invalid_cancel_arguments')
                self.cancel(); return {'status':'ok','data':{'cancel_requested':True}}
            if name not in TOOLS: raise ValueError('unknown_tool')
            _validate(TOOLS[name],args)
            if name in MOODLE_TOOLS:
                if self.moodle is None:
                    from assisthub_core.contracts import make_tool_response
                    from datetime import datetime, timezone
                    return make_tool_response(name, 'unavailable', datetime.now(timezone.utc).isoformat(),
                                              error='school_moodle_not_configured')
                # Remote Gateway I/O runs outside the learning transaction and
                # never invokes the learning runner or enrolls course material.
                try:
                    return await asyncio.to_thread(self.moodle.call, name, args)
                except Exception:
                    return {'status':'unknown','data':None,'error':'school_moodle_outcome_unconfirmed'}
            if name=='manage_learning' and args['operation'] in ('pause','revoke'):
                self.cancel(args['enrollment_id'])
            key=self._enroll(event) if name=='enroll_learning_book' else None
            token=threading.Event(); eid=args.get('enrollment_id')
            acquired=False
            if name=='study_book':
                acquired=self._slots.acquire(blocking=False)
                if not acquired:
                    return {'status':'unknown','data':None,'error':'school_execution_busy'}
                with self._lock: self._tokens[token]=eid
            try:
                runner=self.runner('book_note',eid or event['event_id'],token)
                bridge=Bridge(SchoolService(self.learning,runner), enrollment_key=lambda:key)
                result=await bridge.call_tool(name,args)
                return result
            finally:
                with self._lock: self._tokens.pop(token,None)
                if acquired: self._slots.release()
        except ReaderError as exc:
            errors={
                'unit_has_no_extractable_text':'材料含无法提取文本的扫描或空页；当前不支持 OCR，未入学。',
                'encrypted_pdf_unsupported':'当前不支持加密 PDF，未入学。',
                'encrypted_epub_unsupported':'当前不支持加密 EPUB，未入学。',
                'pdf_converter_version_mismatch':'内置 PDF 转换依赖版本不匹配，未入学。',
            }
            return {'status':'failed','data':None,'error':errors.get(str(exc),'材料未能完成内置文本转换，未入学；请检查文件及转换依赖。')}
        except Exception:
            if executing_host:
                return {'status':'unknown','data':None,'error':'skill_release_outcome_unconfirmed'}
            return refused()


class AuthenticatedBridge(Bridge):
    """Only the native hook may add _school_turn; it is absent from tool schemas."""
    def __init__(self, verifier, broker):
        self.verifier, self.broker = verifier, broker

    async def call_tool(self, name, args):
        verified=False
        try:
            if not isinstance(args,dict) or name not in TOOLS:
                raise ValueError('invalid_school_tool')
            clean=dict(args); credential=clean.pop('_school_turn',None)
            _validate(TOOLS[name],clean)
            # Broker consumes nonce; local MCP verification never burns it first.
            self.verifier.verify(credential,name,clean,consume=False)
            verified=True
            return await self.broker.call(name,clean,credential)
        except Exception:
            if verified:return {'status':'unknown','data':None,'error':'school_call_outcome_unconfirmed'}
            return refused()
