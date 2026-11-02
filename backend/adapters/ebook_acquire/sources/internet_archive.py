from urllib.parse import quote
from .base import Page
from ..identity import identity_id


def first(value):
    return value[0] if isinstance(value,list) and value else value


class InternetArchive:
    source_id='internet_archive'

    def __init__(self, transport):
        self.transport=transport

    def search(self, query, cursor=None):
        page=int(cursor or 1)
        # Search language values are quoted, never injected as IA query syntax.
        title=str(query.get('title') or query.get('isbn') or '').replace('\\','\\\\').replace('"','\\"')
        data=self.transport.get('https://archive.org/advancedsearch.php',
            {'q':'title:"'+title+'"','page':page,'rows':100,'output':'json','fl[]':'identifier'})['response']
        rows=[]
        for d in data['docs']:
            ident=d['identifier']
            rows.append({'candidate_id':identity_id('ia',[ident]),'source_record_id':ident,
                'source_id':self.source_id,'title':d.get('title',query.get('title')),
                'authors':[],'source_refs':['https://archive.org/details/'+quote(ident,safe='')],
                'access_kind':'metadata_only','download_url':None,'item_id':ident})
        total=data.get('numFound')
        more=page*100<total if isinstance(total,int) else len(rows)==100
        return Page(rows,str(page+1) if more else None)

    def files(self, item_id):
        data=self.transport.get('https://archive.org/metadata/'+quote(item_id,safe=''),{})
        m=data.get('metadata',{})
        restricted = any(m.get(k) in (True,'true','1',1) for k in ('is_dark','access-restricted-item'))
        collection=m.get('collection',[])
        if isinstance(collection,str):
            collection=[collection]
        borrow='inlibrary' in collection or 'lendinglibrary' in collection
        result=[]
        for f in data.get('files',[]):
            name=f.get('name','')
            fmt='pdf' if name.lower().endswith('.pdf') else 'epub' if name.lower().endswith('.epub') else None
            if fmt is None:
                continue
            # Filename security is also enforced by the downloader before request.
            from adapters.resources.safe_paths import validate_filename
            validate_filename(name)
            preview=bool(f.get('preview')) or '_preview' in name.lower() or '_sample' in name.lower()
            access='login_required' if restricted or f.get('private') in (True,'true','1',1) else 'borrow' if borrow else 'preview' if preview else 'direct_download'
            ref='https://archive.org/metadata/'+quote(item_id,safe='')
            creator=m.get('creator',[])
            creator=creator if isinstance(creator,list) else [creator]
            result.append({'candidate_id':identity_id('ia-file',[item_id,name]),'source_record_id':item_id+'/'+name,
                'source_id':self.source_id,'title':first(m.get('title')),'authors':creator,
                'language':first(m.get('language')),'publisher':first(m.get('publisher')),
                'year':first(m.get('date')),'isbns':m.get('isbn',[]) if isinstance(m.get('isbn'),list) else [m.get('isbn')],
                'source_refs':[ref],'filename':name,'format':fmt,'access_kind':access,
                'completeness_status':'partial' if preview else 'unknown',
                'download_url':'https://archive.org/download/'+quote(item_id,safe='')+'/'+quote(name,safe='') if access=='direct_download' else None})
        return result
