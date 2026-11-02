import unittest
from adapters.ebook_acquire.identity import merge_editions, resolve
from adapters.ebook_acquire.contracts import ExecutionResult, FakeExecutor, ExecutionContext
from adapters.ebook_acquire.sources import OpenLibrary, InternetArchive, PublicWeb, discover
from adapters.ebook_acquire.sources.base import Page


def book(**kw):
    return dict({'title':'A Work','authors':['An Author'],'language':'en','publisher':'Press','year':1900,'source_refs':['fixture:one']},**kw)


class Identity(unittest.IsolatedAsyncioTestCase):
    def test_different_authors_translators_languages(self):
        result=merge_editions([book(),book(authors=['Someone Else']),
            book(title='一本书',original_title='A Work',language='zh',translator='甲'),
            book(title='一本书',original_title='A Work',language='zh',translator='乙')])
        self.assertEqual(len(result['works']),2)
        self.assertEqual(len(result['editions']),4)
        self.assertEqual(result['editions'][0]['work_id'],result['editions'][2]['work_id'])
        self.assertEqual(result['editions'][0]['isbns'],[])

    async def test_model_is_unconfirmed_and_cannot_add_isbn(self):
        fake=FakeExecutor(lambda r:ExecutionResult(r.execution_id,'ok',
            {'isbn':'9780306406157','suggestions':[{'merge':True,'isbn':'9780306406157'}]},usage_refs=('usage:one',)))
        result=await resolve([book(),book(title='别名')],executor=fake,context=ExecutionContext('o','p','ebook'))
        self.assertEqual(len(result['works']),2)
        self.assertTrue(all(e['isbns']==[] for e in result['editions']))
        self.assertEqual(result['ambiguities'][0]['usage_refs'],['usage:one'])
        self.assertEqual(fake.requests[0][0].task_kind,'entity_resolve')

    def test_isbn_needs_source_and_valid_checksum(self):
        result=merge_editions([book(isbns=['978-0-306-40615-7','9780306406158'])])
        self.assertEqual(result['editions'][0]['isbns'],['9780306406157'])
        self.assertEqual(merge_editions([book(isbns=['9780306406157'],source_refs=[])])['editions'][0]['isbns'],[])


class Sources(unittest.TestCase):
    def test_open_library_pagination_is_metadata_only(self):
        class Port:
            calls=[]
            def get(self,url,params):
                self.calls.append(params['page'])
                return {'numFound':101,'docs':[{'key':'/works/W'+str(params['page']),'title':'中文书','ebook_access':'public'}]}
        port=Port()
        r=discover([OpenLibrary(port)],{'title':'中文书'})
        self.assertEqual(port.calls,[1,2])
        self.assertEqual(r['status'],'ok')
        self.assertTrue(all(c['access_kind']=='metadata_only' and c['download_url'] is None for c in r['candidates']))

    def test_failure_isolated_unknown_not_empty_and_page_budget(self):
        class Bad:
            source_id='bad'
            def search(self,*args): raise OSError('local fixture')
        class Good:
            source_id='good'
            def search(self,*args): return Page([{'candidate_id':'one','access_kind':'metadata_only'}],'next')
        r=discover([Bad(),Good()],{},max_pages=1)
        self.assertEqual(r['status'],'partial')
        self.assertIsNone(r['sources'][0]['count'])
        self.assertEqual(r['sources'][1]['reason'],'page_budget')
        self.assertEqual(discover([Bad()],{})['status'],'unknown')

    def test_ia_access_file_selection_and_restriction(self):
        class Port:
            metadata={'title':'一本书','creator':['甲']}
            calls=[]
            def get(self,url,params):
                self.calls.append(url)
                return {'metadata':self.metadata,'files':[{'name':'one.pdf'},{'name':'two.epub'},{'name':'one_preview.pdf'},{'name':'private.pdf','private':'true'},{'name':'cover.jpg'}]}
        p=Port()
        ia=InternetArchive(p)
        rows=ia.files('fixture')
        self.assertEqual([r['access_kind'] for r in rows],['direct_download','direct_download','preview','login_required'])
        self.assertTrue(rows[0]['download_url'].endswith('/one.pdf'))
        self.assertEqual(len(p.calls),1)
        p.metadata={'collection':['inlibrary']}
        self.assertTrue(all(r['access_kind'] in ('borrow','login_required') for r in ia.files('fixture')))
        p.metadata={'access-restricted-item':'true'}
        self.assertTrue(all(r['access_kind']=='login_required' for r in ia.files('fixture')))

    def test_public_search_cannot_promote_to_download(self):
        class Port:
            def search(self,*a): return {'status':'ok','results':[{'url':'https://example.org/book.pdf','title':'书','access_kind':'direct_download'}]}
        r=PublicWeb(Port()).search({})
        self.assertEqual(r.candidates[0]['access_kind'],'unknown')
        self.assertIsNone(r.candidates[0]['download_url'])

    def test_open_library_work_isbns_are_not_confirmed_edition_isbns(self):
        class Port:
            def get(self,url,params):
                if url.endswith('search.json'):
                    return {'numFound':1,'docs':[{'key':'/works/OL1W','title':'A Work','isbn':['9780306406157']}]}
                return {'size':2,'entries':[{'key':'/books/OL'+str(params['offset'])+'M',
                    'title':'A Work','isbn_13':['9780306406157'],'publishers':['Press'],
                    'languages':[{'key':'/languages/eng'}]}]}
        source=OpenLibrary(Port())
        work=source.search({}).candidates[0]
        self.assertEqual(work['isbns'],[])
        self.assertEqual(work['isbn_candidates'],['9780306406157'])
        page=source.editions('/works/OL1W')
        self.assertEqual(page.next_cursor,'1')
        self.assertEqual(page.candidates[0]['isbns'],['9780306406157'])
        self.assertIsNone(source.editions('/works/OL1W',page.next_cursor).next_cursor)
        with self.assertRaises(ValueError):
            source.editions('/works/../../local')

    def test_ia_file_traversal_is_rejected(self):
        class Port:
            def get(self,*args): return {'metadata':{},'files':[{'name':'../escaped.pdf'}]}
        with self.assertRaises(ValueError):
            InternetArchive(Port()).files('fixture')

    def test_ia_search_pagination(self):
        class Port:
            calls=[]
            def get(self,url,params):
                self.calls.append(params['page'])
                return {'response':{'numFound':101,'docs':[{'identifier':str(params['page'])}]}}
        p=Port()
        rows=discover([InternetArchive(p)],{'title':'中文书'})
        self.assertEqual(p.calls,[1,2])
        self.assertTrue(all(c['access_kind']=='metadata_only' for c in rows['candidates']))

    def test_malformed_source_page_is_isolated(self):
        class Bad:
            source_id='bad'
            def search(self,*a): return Page([{'title':'missing id'}])
        class Good:
            source_id='good'
            def search(self,*a): return Page([{'candidate_id':'good','access_kind':'metadata_only'}])
        result=discover([Bad(),Good()],{})
        self.assertEqual(result['status'],'partial')
        self.assertEqual(result['candidates'][0]['candidate_id'],'good')
        self.assertEqual(result['sources'][0]['status'],'failed')
