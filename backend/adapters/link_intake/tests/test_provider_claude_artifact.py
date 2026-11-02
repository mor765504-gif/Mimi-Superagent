"""Small authored Flight data. Source is inert, never executed."""
import hashlib
import importlib.util
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from adapters.link_intake.errors import ProviderResolutionError
from adapters.link_intake.fetch import SecureFetcher
from adapters.link_intake.locators import EphemeralLocators
from adapters.link_intake.retention import HostBinding

SID = '11111111-2222-4333-8444-555555555555'
OTHER = 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee'
URL = 'https://claude.ai/public/artifacts/' + SID
EMBED = 'https://claude.site/public/artifacts/' + SID + '/embed'
NOW = datetime(2026, 10, 13, tzinfo=timezone.utc)


def props(content='$af', sid=SID):
    return ['$', '$L1', None, {'artifactId': sid, 'artifact':
            {'title': 'Example', 'type': 'application/vnd.ant.react', 'content': content}}]


def flight(source='const Example = () => "中文 `````";\n', extra='', content='$af', sid=SID):
    return ('4:I[1,[],"default"]\ne:X\ne:C\ne:X\n0:HL["/example.css","style"]\n'
            '0:HL["/other.css","style"]\naf:T' + format(len(source.encode()), 'x') + ',' + source +
            '\n10:' + json.dumps(props(content, sid)) + '\n' + extra)


def page(stream=None, split=False):
    stream = flight() if stream is None else stream
    chunks = [stream[:17], stream[17:37], stream[37:]] if split else [stream]
    return ('<html><body>' + ''.join('<script>self.__next_f.push(' + json.dumps([1, x]) + ')</script>'
                                    for x in chunks) + '</body></html>').encode()


class PublishedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        name='adapters.link_intake.providers.claude_artifact'
        cls.module = __import__(name, fromlist=['x']) if importlib.util.find_spec(name) else None

    def parser(self, raw, sid=SID, url=EMBED):
        self.assertIsNotNone(self.module, 'published Artifact parser is absent')
        return self.module.parse_published_artifact(raw, sid, url)

    def refuse(self, raw, sid=SID, url=EMBED):
        self.assertIsNotNone(self.module)
        with self.assertRaises(ProviderResolutionError):
            self.module.parse_published_artifact(raw, sid, url)

    def test_split_multibyte_source_bound_to_structured_identity(self):
        source='const Example = () => "中文 `````";\n'
        p = self.parser(page(split=True))
        self.assertEqual(p['id'],SID)
        self.assertEqual(p['content'],source)
        self.assertEqual(p['source_sha256'],hashlib.sha256(source.encode()).hexdigest())
        self.assertEqual(p['source_bytes'],len(source.encode()))
        self.assertFalse(p['rendered'])
        self.assertEqual(p['external_resources'],'unknown')
        self.assertEqual(p['source_snapshot_sha256'],hashlib.sha256(page(split=True)).hexdigest())
        self.assertIn('``````jsx',self.module.to_markdown(p))

    def test_text_length_is_bytes_and_truncation_fails_closed(self):
        self.refuse(page('af:T2,中\n10:'+json.dumps(props())+'\n'))
        self.refuse(page('af:T100,small\n10:'+json.dumps(props())+'\n'))

    def test_source_record_prefixes_do_not_become_data_records(self):
        source='10:'+json.dumps(props('fake',OTHER))+'\naf:T8,notcode\n'
        p=self.parser(page(flight(source)))
        self.assertEqual(p['content'],source)

    def test_transport_props_and_request_identity_must_agree(self):
        self.refuse(page(),url='https://claude.site/public/artifacts/'+OTHER+'/embed')
        self.refuse(page(flight(sid=OTHER)))
        self.refuse(page(),url='https://evil.example/public/artifacts/'+SID+'/embed')

    def test_missing_cyclic_and_ambiguous_source_references(self):
        self.refuse(page(flight(content='$bb')))
        self.refuse(page('bb:"$cc"\ncc:"$bb"\n10:'+json.dumps(props('$bb'))+'\n'))
        self.refuse(page(flight(extra='11:'+json.dumps(props('other'))+'\n')))

    def test_duplicate_data_ids_fail_despite_valid_repeated_controls(self):
        self.parser(page())
        self.refuse(page(flight(extra='af:"second source"\n')))
        self.refuse(page(flight(extra='10:'+json.dumps(props())+'\n')))

    def test_shell_and_unanchored_script_body_are_not_source(self):
        self.refuse(b'<html>Claude Artifact</html>')
        raw=page().replace(b'self.__next_f.push(',b'evil();self.__next_f.push(')
        self.refuse(raw)
        self.refuse(page(flight())[:-15])

    def test_nonexecutable_data_script_is_not_flight(self):
        for attrs in (b'type="application/json"', b'type="application/ld+json"',
                      b'type="text/plain"', b'type="importmap"', b'nomodule',
                      b'language="json"', b'type="\xc2\xa0text/javascript\xc2\xa0"',
                      b'type="application/json" type="text/javascript"'):
            with self.subTest(attrs=attrs):
                self.refuse(page().replace(b'<script>', b'<script ' + attrs + b'>'))

    def test_external_script_ignored_body_is_not_flight(self):
        for attrs in (b'src="/irrelevant.js"', b'SRC', b'src=""',
                      b'src="" src="/irrelevant.js"'):
            with self.subTest(attrs=attrs):
                self.refuse(page().replace(b'<script>', b'<script ' + attrs + b'>'))

    def test_template_subtree_is_not_flight(self):
        for wrapper in (b'<template>{}</template>',
                        b'<template><template>{}</template></template>',
                        b'<template/>{}</template>'):
            with self.subTest(wrapper=wrapper):
                self.refuse(wrapper.replace(b'{}', page()))

    def test_eligible_inline_script_attributes_and_template_exit(self):
        for attrs in (b'', b'type="text/javascript"', b'type="application/javascript"',
                      b'type="module"', b'TYPE=" text/javascript "', b'type=""',
                      b'language="javascript"', b'type="" language="json"',
                      b'type="module" nomodule',
                      b'type="text/javascript" type="application/json"'):
            with self.subTest(attrs=attrs):
                raw = page(split=True).replace(b'<script>', b'<script ' + attrs + b'>')
                parsed = self.parser(b'<template><template></template></template>' + raw)
                self.assertEqual(parsed['content'], 'const Example = () => "中文 `````";\n')
                self.assertEqual(parsed['source_snapshot_sha256'],
                                 hashlib.sha256(b'<template><template></template></template>' + raw).hexdigest())

    def test_inert_raw_text_context_cannot_supply_flight_or_close_template(self):
        for tag in (b'textarea', b'title', b'xmp', b'iframe', b'noembed', b'noframes', b'noscript'):
            with self.subTest(tag=tag):
                wrapped = b'<' + tag + b'>' + page() + b'</' + tag + b'>'
                self.refuse(wrapped)
                self.refuse(b'<template><' + tag + b'></template></' + tag + b'>' + page())

    def titled_artifact(self, title):
        node = props('literal source with ``````` fence')
        node[3]['artifact']['title'] = title
        # Flight carries JSON escapes, so HTMLParser never sees a title's closing tag.
        raw = page('10:' + json.dumps(node).replace('<', '\\u003c') + '\n')
        parsed = self.parser(raw)
        self.assertEqual(parsed['source_snapshot_sha256'], hashlib.sha256(raw).hexdigest())
        self.assertEqual(parsed['content'], 'literal source with ``````` fence')
        self.assertFalse(parsed['rendered'])
        self.assertEqual(parsed['external_resources'], 'unknown')
        return parsed

    def test_title_html_is_inert_but_canonical_title_is_preserved(self):
        title = '<script>alert(1)</script><img src=x onerror=alert(2)>'
        parsed = self.titled_artifact(title)
        self.assertEqual(parsed['title'], title)
        md = self.module.to_markdown(parsed)
        self.assertNotIn('<script>', md)
        self.assertNotIn('<img', md)
        self.assertIn('&lt;script&gt;', md)
        self.assertIn('````````jsx\nliteral source with ``````` fence\n````````', md)
        md.encode('utf-8')

    def test_title_links_images_and_markdown_metacharacters_are_inert(self):
        title = '中文 [link](https://example.test) ![image](x) *bold* _em_ `code` # {x} \\ & <tag>'
        parsed = self.titled_artifact(title)
        self.assertEqual(parsed['title'], title)
        heading = self.module.to_markdown(parsed).split('\n\n')[0]
        self.assertTrue(heading.startswith('# 中文 '))
        for active in ('[link](', '![image](', '*bold*', '_em_', '`code`', '<tag>'):
            self.assertNotIn(active, heading)
        self.assertIn('\\[link\\]\\(', heading)
        self.assertIn('\\!\\[image\\]\\(', heading)
        self.assertIn('\\*bold\\*', heading)
        self.assertIn('\\_em\\_', heading)
        self.assertIn('\\`code\\`', heading)
        self.assertIn('&amp;', heading)
        self.assertIn('&lt;tag&gt;', heading)
        heading.encode('utf-8')

    def test_multiline_title_cannot_break_heading_boundary(self):
        for title in ('heading\n<script>evil()</script>', 'heading\r\n![image](x)',
                      'heading\n\n# injected'):
            with self.subTest(title=title):
                parsed = self.titled_artifact(title)
                self.assertIsNone(parsed['title'])
                self.assertEqual(self.module.to_markdown(parsed).split('\n\n')[0],
                                 '# Claude published Artifact')

    def test_isolated_surrogate_title_is_invalid_optional_metadata(self):
        for title in ('\ud800', 'prefix\udfff'):
            with self.subTest(title=ascii(title)):
                parsed = self.titled_artifact(title)
                self.assertIsNone(parsed['title'])
                self.module.to_markdown(parsed).encode('utf-8')
                json.dumps(parsed, ensure_ascii=False).encode('utf-8')

    def test_literal_source_and_simple_text_reference(self):
        p=self.parser(page('11:'+json.dumps(props('literal source'))+'\n'))
        self.assertEqual(p['content'],'literal source')
        p=self.parser(page('aa:"$bb"\nbb:"source"\n11:'+json.dumps(props('$aa'))+'\n'))
        self.assertEqual(p['content'],'source')

    def test_strict_framing_unknown_tag_duplicate_json_and_empty_source(self):
        for stream in [flight(extra='9:Z[1]\n'),flight(content=''),
                       '10:["$","$L1",null,{"artifactId":"'+SID+'","artifactId":"'+SID+'"}]\n']:
            self.refuse(page(stream))

    def test_provider_capture_single_fetch_exact_original_and_revalidate(self):
        self.assertIsNotNone(self.module)
        raw=page(); tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        root=Path(tmp.name);root.chmod(0o700)
        class Response:
            status=200;headers={'content-type':'text/html'}
            def __init__(self):self.raw=raw
            def read(self,n):out,self.raw=self.raw[:n],self.raw[n:];return out
            def close(self):pass
        class Transport:
            def __init__(self):self.calls=[]
            def open(self,url,addresses):self.calls.append(url);return Response()
        t=Transport();f=SecureFetcher(root,clock=lambda:NOW,resolver=lambda *_:('93.184.216.34',),transport=t)
        loc=EphemeralLocators(HostBinding('test','ai','public'),clock=lambda:NOW)
        provider=self.module.ClaudePublishedArtifactProvider(f,loc,clock=lambda:NOW)
        self.assertTrue(provider.can_handle(URL));self.assertTrue(provider.can_handle(EMBED))
        for bad in [URL+'?x=1',URL+'/',URL+'#a','https://claude.ai/share/'+SID,EMBED.replace('/public/','/')]:
            self.assertFalse(provider.can_handle(bad))
        r=provider.resolve(URL,{'capture_original':True});c=r.candidates[0]
        self.assertEqual(r.source,'claude_artifact');self.assertEqual(r.kind,'document')
        stage=f.fetch(c,loc.resolve(c.locator,binding=loc.binding))
        self.assertEqual((root/stage.name).read_bytes(),raw)
        self.assertEqual(t.calls,[EMBED])
        provider.validate_original(r,c,stage)
        self.assertEqual(provider.describe_original(r,c,stage)['requested_scope'],'public_published_artifact')
        f.discard(stage)

    def test_literal_text_record_dollar_crlf_and_fake_records_are_preserved(self):
        source = '$aa\r\n10:{"fake":"props"}\r\n```\r\n'
        self.assertEqual(self.parser(page(flight(source)))['content'].encode(), source.encode())
        self.assertEqual(self.parser(page('10:' + json.dumps(props('$$literal')) + '\n'))['content'], '$literal')

    def test_anonymous_controls_and_dynamic_record_ids(self):
        stream = flight().replace('0:HL', ':HL').replace('af:T', '123:T').replace('"$af"', '"$123"')
        stream = stream.replace('10:[', 'abc:[')
        self.assertEqual(self.parser(page(stream))['content'], self.parser(page())['content'])
        self.refuse(page(':[1]\n' + flight()))
        self.refuse(page(flight(extra='4:I[2,[],"default"]\n')))

    def test_parser_byte_depth_and_channel_budgets(self):
        from unittest.mock import patch
        self.refuse(b'<html>\xff</html>')
        self.refuse(page('10:' + '[' * 65 + '0' + ']' * 65 + '\n'))
        self.refuse(page().replace(b'[1, ', b'[true, '))
        self.refuse(page().replace(b'[1, ', b'[2, '))
        with patch.object(self.module, '_MAX_BYTES', 32):
            self.refuse(page())
        with patch.object(self.module, '_MAX_RECORDS', 2):
            self.refuse(page())

    def host(self, *, raw=None, status=200, headers=None, resolver=None, **provider_options):
        self.assertIsNotNone(self.module)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        root.chmod(0o700)
        class Response:
            def __init__(self):
                self.status = status
                self.headers = {'content-type': 'text/html'} if headers is None else headers
                self.raw = page() if raw is None else raw
            def read(self, n):
                out, self.raw = self.raw[:n], self.raw[n:]
                return out
            def close(self): pass
        class Transport:
            def __init__(self): self.calls = []
            def open(self, url, addresses):
                self.calls.append(url)
                return Response()
        t = Transport()
        f = SecureFetcher(root, clock=lambda: NOW, resolver=resolver or (lambda *_: ('93.184.216.34',)), transport=t)
        loc = EphemeralLocators(HostBinding('test', 'ai', 'public'), clock=lambda: NOW)
        provider = self.module.ClaudePublishedArtifactProvider(f, loc, clock=lambda: NOW, **provider_options)
        return provider, f, t

    def test_resolution_failures_clean_staging_without_fallback(self):
        from unittest.mock import patch
        from adapters.link_intake.fetch import FetchError
        for options in [dict(raw=b'<html>shell only</html>'), dict(max_page_bytes=32),
                        dict(raw=page(flight(sid=OTHER))),
                        dict(headers={'content-type': 'application/json'}), dict(status=403)]:
            with self.subTest(options=list(options)):
                provider, f, t = self.host(**options)
                with self.assertRaises((ProviderResolutionError, FetchError)):
                    provider.resolve(URL, {'capture_original': True})
                self.assertEqual(t.calls, [EMBED])
                self.assertEqual(list(f.root.iterdir()), [])
        provider, f, t = self.host()
        with patch.object(f, 'bind_capture', side_effect=FetchError('capture_refused')):
            with self.assertRaises(FetchError):
                provider.resolve(URL, {'capture_original': True})
        self.assertEqual(list(f.root.iterdir()), [])
        provider, f, t = self.host()
        provider.resolve(URL, {})
        self.assertEqual(list(f.root.iterdir()), [])

    def test_redirect_and_ssrf_refuse_before_second_request(self):
        from adapters.link_intake.fetch import FetchError
        for target in ['https://evil.example/public/artifacts/' + SID + '/embed',
                       'http://claude.site/public/artifacts/' + SID + '/embed']:
            provider, f, t = self.host(status=302, headers={'location': target})
            with self.assertRaises(FetchError):
                provider.resolve(URL, {'capture_original': True})
            self.assertEqual(t.calls, [EMBED])
            self.assertEqual(list(f.root.iterdir()), [])
        provider, f, t = self.host(resolver=lambda *_: ('127.0.0.1',))
        with self.assertRaises(FetchError):
            provider.resolve(URL, {'capture_original': True})
        self.assertEqual(t.calls, [])
        self.assertEqual(list(f.root.iterdir()), [])

    def test_expiry_and_tampered_stage_binding_fail_closed(self):
        from dataclasses import replace
        from datetime import timedelta
        from adapters.link_intake.fetch import FetchError
        provider, f, t = self.host()
        f.clock = lambda: NOW + timedelta(hours=2)
        with self.assertRaises(FetchError):
            provider.resolve(URL, {'capture_original': True})
        self.assertEqual(t.calls, [])
        provider, f, t = self.host()
        times = iter([NOW, NOW + timedelta(hours=2)])
        provider.clock = lambda: next(times)
        with self.assertRaises(ProviderResolutionError):
            provider.resolve(URL, {'capture_original': True})
        self.assertEqual(list(f.root.iterdir()), [])
        provider, f, t = self.host()
        r = provider.resolve(URL, {'capture_original': True})
        c = r.candidates[0]
        stage = f.fetch(c, provider.locators.resolve(c.locator, binding=provider.locators.binding))
        for bad in [replace(r, source='claude'), replace(r, source_id=OTHER), replace(r, access='private')]:
            with self.assertRaises(ProviderResolutionError):
                provider.validate_original(bad, c, stage)
        with self.assertRaises(ProviderResolutionError):
            provider.validate_original(r, replace(c, candidate_id='unissued'), stage)
        with self.assertRaises(ProviderResolutionError):
            provider.validate_original(r, c, replace(stage, effective_url=EMBED.replace(SID, OTHER)))
        (f.root / stage.name).write_bytes(b'<html>changed</html>')
        with self.assertRaises(FetchError):
            provider.validate_original(r, c, stage)
        self.assertEqual(len(t.calls), 1)

    def test_published_scope_keeps_resources_unknown_and_snapshot_separate(self):
        from adapters.link_intake.providers.claude import ClaudeProvider
        provider, f, t = self.host()
        snapshot = ClaudeProvider(f, provider.locators, clock=lambda: NOW)
        self.assertFalse(snapshot.can_handle(URL))
        self.assertFalse(provider.can_handle('https://claude.ai/share/' + SID))
        r = provider.resolve(URL, {'capture_original': True})
        c = r.candidates[0]
        stage = f.fetch(c, provider.locators.resolve(c.locator, binding=provider.locators.binding))
        completeness = provider.describe_original(r, c, stage)
        self.assertEqual(completeness['text'], {'status': 'complete', 'expected': 1, 'observed': 1})
        for name in ('media', 'attachments'):
            self.assertEqual(completeness[name], {'status': 'unknown', 'expected': None, 'observed': 0})
        f.discard(stage)
        self.assertEqual(list(f.root.iterdir()), [])

    @unittest.skipUnless(os.environ.get('LINK12_NATIVE_CORE') == '1',
                         'native Core Unix socket requires LINK12_NATIVE_CORE=1 and socket permission')
    def test_native_core_adoption_readback_and_current_authority(self):
        from unittest.mock import patch
        from assisthub_core.server import CoreServer
        from assisthub_core.core_protocol import CoreClient
        from adapters.link_intake.service import LinkIntakeService, ProviderRegistry
        from adapters.link_intake.retention import Retention, AuthorizationError
        from adapters.link_intake.tests.test_service import Authority, NoDomainRecords
        provider, f, t = self.host()
        tmp = tempfile.TemporaryDirectory(dir='/tmp', prefix='link12-ai-')
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        authority = Authority()
        retention = Retention(root / 'retained', authority, existing_records=NoDomainRecords())
        with patch.dict(os.environ, {'ASSISTHUB_MATERIAL_STAGING_DIR': str(f.root)}):
            server = CoreServer(root / 'db', root / 'blobs', root / 'public.sock',
                                host_socket_path=root / 'host.sock', service_scopes={})
            server.start()
            try:
                service = LinkIntakeService(ProviderRegistry({'claude_artifact': provider}), f,
                    CoreClient(root / 'host.sock'), retention, provider.locators.binding,
                    provider.locators, clock=lambda: NOW, provider_context={'capture_original': True})
                authority.allowed = False
                self.assertEqual(service.resolve(URL).status, 'needs_authorization')
                self.assertEqual(t.calls, [])
                authority.allowed = True
                resolved = service.resolve(URL)
                self.assertEqual(resolved.status, 'ok')
                fetched = service.fetch(resolved.result, ['original_html'])[0]
                self.assertEqual(fetched.status, 'ok')
                authority.allowed = False
                self.assertEqual(service.adopt(fetched.result).status, 'needs_authorization')
                self.assertEqual(list((root / 'blobs').iterdir()), [])
                authority.allowed = True
                adopted = service.adopt(fetched.result)
                self.assertEqual(adopted.status, 'ok')
                self.assertEqual(dict(adopted.original.source_ref), {
                    'source': 'claude_artifact', 'source_id': SID, 'url': URL, 'access': 'public'})
                self.assertEqual(adopted.original.sha256, hashlib.sha256(page()).hexdigest())
                self.assertEqual((root / 'blobs' / adopted.original.blob_ref).stat().st_size, len(page()))
                self.assertEqual(service.read(adopted.result,
                    lambda m: (root / 'blobs' / m.blob_ref).read_bytes()), page())
                authority.allowed = False
                with self.assertRaises(AuthorizationError):
                    service.read(adopted.result, lambda m: page())
                self.assertEqual(t.calls, [EMBED])
                self.assertEqual(list(f.root.iterdir()), [])
            finally:
                server.stop()
