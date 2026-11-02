"""Public metadata; IA direct files require explicit rights or reviewed item IDs."""
import re
from urllib.parse import quote
from adapters.ebook_acquire.sources.base import Page
from adapters.ebook_acquire.sources.internet_archive import InternetArchive
from adapters.ebook_acquire.sources.open_library import OpenLibrary
from adapters.resources.safe_paths import validate_filename

LICENSES=frozenset({'https://creativecommons.org/publicdomain/mark/1.0/',
    'https://creativecommons.org/publicdomain/zero/1.0/'} | {
    'https://creativecommons.org/licenses/'+name+'/'+version+'/'
    for name in ('by','by-sa') for version in ('2.0','2.5','3.0','4.0')})


def archive_mirror_url(metadata, item_id, filename):
    """Normalize only the observed IA storage layout, never arbitrary metadata URLs.

    Missing/unrecognized routing keeps the original archive.org URL; the existing
    transport still rejects redirects. This helper grants no rights or access.
    """
    validate_filename(filename)
    if (not isinstance(item_id,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,99}',item_id)
            or metadata.get('metadata',{}).get('identifier')!=item_id):
        return None
    directory=metadata.get('dir')
    if not isinstance(directory,str) or not re.fullmatch(r'/[0-9]{1,3}/items/'+re.escape(item_id),directory):
        return None
    for key in ('d1','d2'):
        host=metadata.get(key)
        if isinstance(host,str) and re.fullmatch(r'ia[0-9]{6}\.us\.archive\.org',host):
            return 'https://'+host+directory+'/'+quote(filename,safe='')
    return None


class LegalArchive:
    source_id='internet_archive'
    def __init__(self,transport,allowlist=()):
        self.transport=transport; self.allowlist=frozenset(allowlist)
    def search(self,query,cursor=None):
        page=int(cursor or 1)
        if not 1<=page<=20:raise ValueError('source_page_limit')
        exact='archive_item' in query
        if exact:
            ident=query['archive_item']
            if not isinstance(ident,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,99}',ident):
                raise ValueError('invalid_archive_item')
            if page!=1:raise ValueError('archive_item_has_no_next_page')
            # A requested locator, not a candidate: authoritative metadata below
            # must match it before the shared file/access/rights normalization.
            docs=[{'identifier':ident}]; total=1
        else:
            title=str(query.get('title') or query.get('isbn') or '').replace('\\','\\\\').replace('"','\\"')
            data=self.transport.get('https://archive.org/advancedsearch.php',
                {'q':'title:"'+title+'"','page':page,'rows':5,'output':'json','fl[]':'identifier'})['response']
            docs=data['docs']; total=data.get('numFound')
            if len(docs)>5:raise ValueError('source_item_limit')
        candidates=[]
        for item in docs:
            ident=item['identifier']; url='https://archive.org/metadata/'+quote(ident,safe='')
            metadata=self.transport.get(url,{})
            if exact and metadata.get('metadata',{}).get('identifier')!=ident:
                raise ValueError('archive_item_mismatch')
            licence=metadata.get('metadata',{}).get('licenseurl')
            legal=ident in self.allowlist or isinstance(licence,str) and licence in LICENSES
            # Reuse deterministic IA normalization on the *same* metadata snapshot.
            class Snapshot:
                def get(self,endpoint,params):
                    if endpoint!=url:raise ValueError('metadata_snapshot_mismatch')
                    return metadata
            rows=InternetArchive(Snapshot()).files(ident)
            if len(rows)>20:raise ValueError('source_file_limit')
            if not rows:
                from adapters.ebook_acquire.identity import identity_id
                rows=[{'candidate_id':identity_id('ia',[ident]),'source_id':self.source_id,
                       'title':metadata['metadata'].get('title') if exact else item.get('title',query.get('title')),'authors':[],
                       'source_refs':[url],'access_kind':'metadata_only','download_url':None}]
            for row in rows:
                if row['access_kind']=='direct_download' and not legal:
                    row['access_kind']='metadata_only'; row['download_url']=None
                elif row['access_kind']=='direct_download':
                    mirror=archive_mirror_url(metadata,ident,row['filename'])
                    if mirror:row['download_url']=mirror
                if legal:row['rights_evidence']={'metadata_url':url,'license_url':licence if isinstance(licence,str) and licence in LICENSES else None,
                                               'host_item_allowlisted':ident in self.allowlist}
                candidates.append(row)
        more=page*5<total if type(total) is int else len(docs)==5
        return Page(candidates,str(page+1) if more else None)


def sources(metadata,*,archive_allowlist=()):
    return [OpenLibrary(metadata),LegalArchive(metadata,archive_allowlist)]
