"""Synthetic ports only; no network and no private storage."""
import hashlib
from dataclasses import replace
from adapters.capability_contracts import SourceProfile

NOW = '2026-10-03T00:00:00Z'
RULE = 'https://school.example/rule'
NOTICE = 'https://school.example/notice'
FIXED = dict(source_id='synthetic-rule', authority='Synthetic School', jurisdiction='MY',
             campus='Malaysia', topic='rules', official_urls=(RULE,), language='en',
             valid_from=None, valid_to=None, reviewed_at=NOW, access_mode='public')


def profile(**kwargs):
    return replace(SourceProfile(**FIXED), **kwargs)


def entry(source_id='synthetic', **scope):
    campus = scope.get('campus', 'Malaysia')
    jurisdiction = 'AU' if campus == 'Australia' else 'MY'
    return dict(profile=profile(source_id=source_id, jurisdiction=jurisdiction,
                campus=campus, official_urls=(), reviewed_at=None).to_dict(),
        scope=dict(region=None, institution='University', campus=campus, course=None,
                   academic_year=None, topic=None) | scope, status='unverified',
        empty_reason='未经核验：离线合成条目', verification=None,
        update_mechanism=dict(method='page_diff', notes=None), coverage_class='public_school')


def html(text='Submit by Friday', *, menu='Home', footer='2025', updated='Yesterday',
         tracking='one', meta='', extra=''):
    return (f'<html><head>{meta}</head><body><header>Header</header>'
        f'<nav>{menu}</nav><main><h1>Policy</h1><h2>Deadline</h2><p>{text}</p>'
        f'<p><a href="/help?utm_source={tracking}">Help</a></p>'
        f'<p>Last updated: {updated}</p>{extra}</main><footer>{footer}</footer>'
        '<aside>Related</aside><script>ignored</script></body></html>').encode()


def response(body=None, *, status=200, final_url=RULE, content_type='text/html'):
    return dict(status=status, final_url=final_url, content_type=content_type,
                body=html() if body is None else body)


class Fetch:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def fetch(self, url, *, timeout_s, max_bytes):
        self.calls.append((url, timeout_s, max_bytes))
        result = self.responses[url]
        if isinstance(result, Exception):
            raise result
        return result


class Sink:
    def __init__(self):
        self.calls = []

    def put(self, body, media_type):
        self.calls.append((body, media_type))
        return 'blob:fake/' + hashlib.sha256(body).hexdigest()
