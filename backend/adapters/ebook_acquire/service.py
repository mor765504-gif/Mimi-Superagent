"""Tool orchestration through a Core port; external transports are host supplied."""
from pathlib import Path
import hashlib
import os
import re
import stat
from .sources.base import discover
from .identity import merge_editions
from .delivery import Delivery


class EbookService:
    def __init__(self, core, sources, *, transport=None, resolver=None, temp_dir=None, documents=None, cancelled=None):
        self.core, self.sources=core,sources
        self.transport,self.resolver,self.temp_dir=transport,resolver,temp_dir
        self.documents=documents
        self.host_cancelled=cancelled or (lambda: False)

    def find_ebooks(self, query, request_key):
        sources=self.sources
        if isinstance(query,dict) and 'archive_item' in query:
            item=query['archive_item']
            if not isinstance(item,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,99}',item):
                raise ValueError('invalid_archive_item')
            # An exact source selection must not trigger unrelated broad searches.
            sources=[source for source in sources if source.source_id=='internet_archive']
        request=self.core.call('start_ebook_request',{'query':query,'request_key':request_key})
        if request['version']!=1 or request['status']=='cancelled':
            return request
        found=discover(sources,query)
        mapping={c['candidate_id']:merge_editions([c])['editions'][0] for c in found['candidates']}
        candidates=[dict(c,work_id=mapping[c['candidate_id']]['work_id'],edition_id=mapping[c['candidate_id']]['edition_id'])
                    for c in found['candidates']]
        return self.core.call('record_candidates',{'request_id':request['request_id'],
            'expected_version':request['version'],'candidates':candidates,'sources':found['sources'],'status':found['status']})

    def get_ebook_request(self, request_id, view='summary'):
        if view not in ('summary','candidates','sources','history'):
            raise ValueError('invalid_view')
        return self.core.call('read_ebook_request',{'request_id':request_id,'view':view})

    def acquire_ebook(self, request_id, candidate_id, expected_candidate_version, request_key):
        prepared=self.core.call('prepare_acquisition',{'request_id':request_id,'candidate_id':candidate_id,
            'expected_candidate_version':expected_candidate_version,'request_key':request_key})
        if prepared['status']=='needs_user':
            return prepared
        if prepared.get('artifact_id'):
            return self.core.call('read_artifact',{'artifact_id':prepared['artifact_id']})
        if self.transport is None or self.resolver is None or self.temp_dir is None:
            return {'status':'unknown','reason':'download_transport_unconfigured'}
        from adapters.resources.download import download, DownloadError
        from adapters.resources.pdf_verify import verify_pdf
        from adapters.resources.epub_verify import verify_epub
        candidate=prepared['candidate']
        def cancelled():
            if self.host_cancelled():return True
            current=self.core.call('read_ebook_request',{'request_id':request_id})
            return current['status']=='cancelled' or current['version']!=expected_candidate_version
        try:
            result=download(candidate['download_url'],transport=self.transport,resolver=self.resolver,
                temp_dir=self.temp_dir,filename=candidate.get('filename'),cancelled=cancelled,
                max_bytes=getattr(self.core, 'max_adoption_bytes', 100*1024*1024))
        except DownloadError as error:
            if error.code=='cancelled':
                self.core.call('cancel_request',{'request_id':request_id})
            return {'status':error.status,'reason':error.code}
        try:
            fmt=candidate.get('format')
            if fmt not in ('pdf','epub'):
                return {'status':'unknown','reason':'unsupported_format'}
            verify=verify_pdf if fmt=='pdf' else verify_epub
            # Unsupported edition discriminators must remain missing/uncertain,
            # rather than confirming an edition from title and author alone.
            expected={k:candidate[k] for k in ('title','publisher','year','translator','language',
                                              'edition_statement','script') if candidate.get(k)}
            authors=candidate.get('authors',[])
            if len(authors)==1:
                expected['author']=authors[0]
            elif authors:
                expected['authors']=authors  # unsupported multi-author match remains uncertain
            if len(candidate.get('isbns',[]))==1:
                expected['isbn']=candidate['isbns'][0]
            evidence=verify(result.path,expected=expected,source_access=candidate['access_kind'])
            if evidence['format_integrity']!='valid':
                return {'status':'failed' if evidence['format_integrity']=='invalid' else 'unknown','verification':evidence}
            descriptor=os.open(result.path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
            with os.fdopen(descriptor,'rb') as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise ValueError('download_changed')
                content=stream.read(100*1024*1024+1)
            if len(content)!=result.bytes or hashlib.sha256(content).hexdigest()!=result.sha256:
                raise ValueError('download_changed')
            return self.core.call('adopt_artifact',{'acquisition_id':prepared['acquisition_id'],
                'content':content,'media_type':'application/pdf' if fmt=='pdf' else 'application/epub+zip',
                'verification':evidence})
        finally:
            Path(result.path).unlink(missing_ok=True)

    def deliver_ebook(self, artifact_id, request_key, target='current_chat'):
        if self.documents is None:
            return {'status':'unknown','reason':'document_transport_unconfigured'}
        return Delivery(self.core,self.documents).deliver(artifact_id,request_key,target)
