from .base import Page
from ..identity import identity_id


class OpenLibrary:
    source_id='open_library'

    def __init__(self, transport):
        self.transport=transport

    def search(self, query, cursor=None):
        page=int(cursor or 1)
        params={'page':page,'limit':100}
        params.update({k:query[k] for k in ('title','author','isbn') if query.get(k)})
        response=self.transport.get('https://openlibrary.org/search.json',params)
        rows=[]
        for d in response['docs']:
            ref='https://openlibrary.org'+d['key']
            access=d.get('ebook_access')
            # Even "public" availability is only a pointer, not a selected file.
            kind={'borrowable':'borrow','printdisabled':'login_required','no_ebook':'metadata_only'}.get(access,'metadata_only')
            rows.append({'candidate_id':identity_id('ol',[d['key']]),'source_record_id':d['key'],
                'source_id':self.source_id,'title':d.get('title'),'authors':d.get('author_name',[]),
                'isbns':[],'isbn_candidates':d.get('isbn',[]),'record_kind':'work','languages':d.get('language',[]),
                'edition_keys':d.get('edition_key',[]),'source_refs':[ref],
                'access_kind':kind,'download_url':None})
        total=response.get('numFound')
        # Unknown total with a full page needs another bounded page, not success.
        more=(page*100<total) if isinstance(total,int) else len(rows)==100
        return Page(rows,str(page+1) if more else None)

    def editions(self, work_key, cursor=None):
        import re
        if not re.fullmatch(r'/works/OL[0-9]+W',work_key):
            raise ValueError('invalid_work_key')
        offset=int(cursor or 0)
        response=self.transport.get('https://openlibrary.org'+work_key+'/editions.json',{'offset':offset,'limit':100})
        rows=[]
        for d in response['entries']:
            ref='https://openlibrary.org'+d['key']
            publishers=d.get('publishers',[])
            languages=d.get('languages',[])
            rows.append({'candidate_id':identity_id('ol-edition',[d['key']]),'source_record_id':d['key'],
                'source_id':self.source_id,'title':d.get('title'),'authors':[], 'work_key':work_key,
                'author_keys':[a.get('key') for a in d.get('authors',[])],
                'isbns':d.get('isbn_13',[])+d.get('isbn_10',[]),'record_kind':'edition',
                'publisher':publishers[0] if len(publishers)==1 else None,
                'language':languages[0]['key'].rsplit('/',1)[-1] if len(languages)==1 else None,
                'publication_date':d.get('publish_date'),'edition_statement':d.get('edition_name'),
                'source_refs':[ref],'access_kind':'metadata_only','download_url':None})
        total=response.get('size')
        more=offset+len(rows)<total if isinstance(total,int) else len(rows)==100
        return Page(rows,str(offset+len(rows)) if rows and more else None)
