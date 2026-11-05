"""First-import operations using current native approval and Core receipts.

Materials and approval tickets come only from the trusted host.
"""
import hashlib
import json
import os
import re
import uuid
from copy import deepcopy
from decimal import Decimal, InvalidOperation

from adapters.capability_contracts import MaterialRef
from adapters.enterprise_finance.pdf_parser import PDFFinancialParser, PDFSource, MAX_BYTES
from adapters.multimodal.intake import _open_controlled
from assisthub_core.enterprise_finance.jobs import first_import, initial_import_status
from assisthub_core.enterprise_finance.repository import SQLiteRepository


def _facts(cells, selector):
    if not callable(selector):
        raise RuntimeError('enterprise_finance_selector_unconfigured')
    selections=selector(deepcopy(cells))
    if type(selections) is not list or not 1 <= len(selections) <= 100:
        raise ValueError('invalid_revision_selection')
    facts=[]
    for item in selections:
        if type(item) is not dict or set(item) != {'id','cell','currency','unit','period'}:
            raise ValueError('invalid_revision_selection')
        if any(type(item[k]) is not str or not item[k] or item[k] != item[k].strip() for k in ('id','currency','unit','period')):
            raise ValueError('invalid_revision_selection')
        point=item['cell']
        if type(point) is not dict or set(point) != {'page','table','row','column'} or any(type(v) is not int or v < 1 for v in point.values()):
            raise ValueError('invalid_revision_selection')
        found=[c for c in cells if all(c[k] == v for k,v in point.items())]
        if len(found)!=1: raise ValueError('invalid_revision_selection')
        text=found[0]['text'].strip()
        if not re.fullmatch(r'[+-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?',text):
            raise ValueError('invalid_revision_number')
        try:
            number=Decimal(text.replace(',',''))
            if not number.is_finite(): raise ValueError('invalid_revision_number')
        except InvalidOperation as exc: raise ValueError('invalid_revision_number') from exc
        facts.append(dict(id=item['id'],payload=dict(value=str(number),currency=item['currency'],unit=item['unit'],period=item['period']),sources=[found[0]]))
    return facts


def _read_original(service, registry, ref):
    with service.store._lock:
        blob=service.store.conn.execute('SELECT media_type,bytes FROM blobs WHERE sha256=?',(ref.sha256.lower(),)).fetchone()
    if blob is None or blob[0]!='application/pdf' or type(blob[1]) is not int or not 0 < blob[1] <= MAX_BYTES:
        raise PermissionError('current_original_adoption_required')
    if registry.row(ref)['material'] != ref.to_dict(): raise PermissionError('original_registry_mismatch')
    with _open_controlled(registry.resolve(ref),registry.root) as (stream, directory, filename):
        before=os.fstat(stream.fileno()); raw=stream.read(MAX_BYTES+1); after=os.fstat(stream.fileno())
        named=os.stat(filename,dir_fd=directory,follow_symlinks=False)
        fp=lambda s:(s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)
        if fp(before)!=fp(after) or fp(after)!=fp(named) or len(raw)!=blob[1] or not raw.startswith(b'%PDF-') or hashlib.sha256(raw).hexdigest()!=ref.sha256.lower():
            raise PermissionError('original_integrity_failed')
    return raw


def execute(service, port, selector, request_id, operation):
    if operation not in ('import_commit','import_status') or type(request_id) is not str:
        raise ValueError('invalid_enterprise_import')
    with port.effect_context(selector,request_id=request_id) as context:
        # effect_context holds the actual 270 lock and session/fence; no nested UDS.
        row=port._record(selector,request_id)
        ref=MaterialRef.from_dict(context.material_ref); ref.validate()
        if ref.to_dict()!=context.material_ref or ref.kind!='original' or ref.mime!='application/pdf':
            raise PermissionError('current_pdf_original_required')
        native=context.native_binding; binding=context.binding
        profile=native['profile']
        source_binding=(binding.principal,profile,binding.session)
        source_row=port.materials._row(source_binding,row['upload_key'])
        retained=source_row['status']=='cancelled'
        if retained:
            from adapters.multimodal.ui26_materials import accepted_finance_source
            _,registry,_=accepted_finance_source(port.materials,source_binding,row['upload_key'],binding.customer,
                request_key=row['request_key'],pages=context.pages)
        else:
            registry=port.materials._registry(binding.principal,profile,ref.mime)
        projected=dict(customer=binding.customer,principal=binding.principal,profile=profile,
                       session=binding.session,generation=binding.generation)
        intent=dict(upload_key=row['upload_key'],material=ref.to_dict(),pages=list(context.pages))
        internal=service.finance_key(binding.customer,context.document_id)
        expected=json.dumps(intent,sort_keys=True,separators=(',',':'),ensure_ascii=False)
        def current(b,i):
            if b!=projected or json.dumps(i,sort_keys=True,separators=(',',':'),ensure_ascii=False)!=expected:
                return False
            if not context.check('enterprise','context','read') or not context.check('financial_document',context.document_id,'read') or not context.check('financial_document',context.document_id,'write'):
                return False
            service._enforce_lifecycle('finance','revise')
            try:
                source_row=port.materials._row((binding.principal,profile,binding.session),row['upload_key'])
                entry=port.bindings._entries.get(selector)
                a=port.bindings.material_authority
                if (source_row['status'] not in (('registered','bound','cancelled') if retained else ('registered','bound')) or json.loads(source_row['material_ref'])!=context.material_ref or entry is None or entry[0]!=native or entry[2]!=binding):
                    return False
                grant=a._grant(native)
                ticket=a.processing._ticket(context.processing_query['ticket'],context.processing_query['binding'])
                if ticket is None or ticket['source_binding']!=native or ticket['connection'] is not grant['connection']:
                    return False
                if not port._read_valid(row,native,grant,context.material_ref) or not port._processing_valid(row,native,context.material_ref): return False
                return a.call('check',context.read_query,None)=={'allowed':True} and a.call('processing_release',context.processing_query,None)=={'allowed':True}
            except (KeyError,TypeError,ValueError,PermissionError): return False
        if len(service._revision_sources)>=128 and not any(k[0]==selector and k[1]==context.document_id for k in service._revision_sources):
            raise RuntimeError('enterprise_revision_sources_full')
        def bind_source(result):
            if result is None: return None
            key=(selector,context.document_id,result['revision'])
            existing=service._revision_sources.get(key)
            record=dict(binding=binding,native=dict(native),read=deepcopy(context.read_query),processing=deepcopy(context.processing_query),document=context.document_id,material=ref,registry=registry)
            if existing is not None:
                if (any(existing[k]!=record[k] for k in ('binding','native','read','processing','document','material')) or existing['registry'].root!=registry.root or existing['registry'].owner!=registry.owner):
                    raise PermissionError('enterprise_revision_source_conflict')
            else:
                entry=port.bindings._entries.get(selector)
                if entry is None: raise PermissionError('current_enterprise_source_required')
                record['provider']=entry[4]
                record['callback']=lambda:service._original_invalidate(selector,'authority_changed')
                entry[4].add_listener(record['callback'])
                service._revision_sources[key]=record
            out=dict(result);out['document_id']=context.document_id;out['request_id']=request_id
            return out
        repo=SQLiteRepository(service.store)
        if operation=='import_status':
            result=initial_import_status(repo,projected,row['request_key'],intent,internal,current)
            return bind_source(result) if result is not None else dict(state='APPROVED',request_id=request_id)
        def produce(document,revision):
            data=_read_original(service,registry,ref)
            if not current(projected,intent): raise PermissionError('current_native_approvals_required')
            parsed=PDFFinancialParser().parse(document,revision,PDFSource(data,context.pages))
            cells=[c.to_cf_cell() for c in parsed.cells]
            return cells,_facts(cells,service.finance_revision_selector)
        result=first_import(repo,projected,row['request_key'],intent,internal,uuid.uuid4().hex,produce,current)
        return bind_source(result)


def status_intent(service, port, selector, args):
    # The intent lookup uses the same current operation policy as status().
    token = port._operation.set('import_status')
    try:
        return _status_intent(service, port, selector, args)
    finally:
        port._operation.reset(token)


def _status_intent(service, port, selector, args):
    """Look up current intent or rebind volatile trusted metadata as UNKNOWN."""
    if type(args) is not dict or set(args)!={'upload_key','request_key','pages'}:
        raise ValueError('invalid_enterprise_import')
    pages=args['pages']
    if type(pages) is not list or not 1<=len(pages)<=10 or any(type(p) is not int or p<1 for p in pages) or pages!=sorted(set(pages)):
        raise ValueError('invalid_enterprise_import')
    with port._lock,port._current(selector,args['upload_key']) as current:
        matches=[r for r in port._requests.values() if r['selector']==selector and r['request_key']==args['request_key']]
        if matches and (len(matches)!=1 or matches[0]['upload_key']!=args['upload_key'] or matches[0]['pages']!=tuple(pages) or matches[0]['identity']!=current[7]):
            raise ValueError('request_key_conflict')
        rid=matches[0]['id'] if matches else None
        state=matches[0]['state'] if matches else None
    if rid is None:
        return port.rebind_status(selector,**args)
    if state!='APPROVED': return port.status(selector,request_id=rid)['payload']
    return execute(service,port,selector,rid,'import_status')
