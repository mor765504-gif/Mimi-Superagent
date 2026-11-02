from .base import Page
from ..identity import identity_id


class PublicWeb:
    source_id='public_web'

    def __init__(self, port):
        self.port=port

    def search(self, query, cursor=None):
        data=self.port.search(query,cursor)
        if data.get('status')!='ok':
            raise ValueError('public_search_unavailable')
        rows=[]
        for r in data.get('results',[]):
            rows.append({'candidate_id':identity_id('web',[r['url']]),'source_id':self.source_id,
                'title':r.get('title'),'authors':[],'source_refs':[r['url']],
                'access_kind':'unknown','download_url':None})
        return Page(rows,data.get('next_cursor'))
