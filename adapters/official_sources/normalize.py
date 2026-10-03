"""Minimal HTML block parser; no network, rendering, or semantic inference."""
import hashlib
import json
import re
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

NOISE_TAGS = frozenset(('nav', 'header', 'footer', 'aside', 'script', 'style', 'noscript'))
BLOCK_TAGS = frozenset(('p', 'li', 'td', 'th', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6'))
VOID_TAGS = frozenset(('area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'))
STAMP = re.compile(r'^(?:last\s+updated(?:\s+(?:on|at))?|最后更新(?:于|时间)?|最後更新(?:於|時間)?)\s*[:：]?\s*.+$', re.I)


def clean_url(url):
    parsed = urlsplit(url)
    params = sorted((k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True)
                    if not k.lower().startswith('utm_') and k.lower() not in ('gclid', 'fbclid', 'msclkid'))
    return urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), parsed.path, urlencode(params), parsed.fragment))


def _date(value):
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return value if parsed.utcoffset() is not None else None
    except (ValueError, AttributeError):
        return None


class Blocks(HTMLParser):
    def __init__(self, url):
        super().__init__(convert_charrefs=True)
        self.url, self.stack, self.sections = url, [], []
        self.headings, self.counts, self.links, self.ordinals = {}, {}, [], {}
        self.paragraph, self.table, self.row, self.column = 0, 0, 0, 0
        self.published_at = self.effective_at = None
        self.is_notice = False
        self.title_parts = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        parent = self.stack[-1] if self.stack else None
        label = ' '.join(attributes.get(k, '') or '' for k in ('id', 'class', 'role', 'aria-label')).lower()
        noise = tag in NOISE_TAGS or any(s in label for s in (
            'cookie', 'navigation', 'banner', 'contentinfo')) or bool(parent and parent['noise'])
        # Head metadata is observed, but is never itself substantive body text.
        if tag == 'meta':
            name = (attributes.get('name') or attributes.get('property') or attributes.get('itemprop') or '').lower()
            value = attributes.get('content')
            if name in ('datepublished', 'article:published_time', 'published_at'):
                self.published_at = _date(value)
            elif name in ('dateeffective', 'effective_at'):
                self.effective_at = _date(value)
            elif name in ('type', 'og:type') and value in ('notice', 'announcement'):
                self.is_notice = True
        if tag == 'table':
            self.table += 1
        table_frame = next((f for f in reversed(self.stack) if f['tag'] == 'table'), None)
        if tag == 'tr' and table_frame:
            table_frame['row'] += 1
            table_frame['column'] = 0
        loc = None
        if tag == 'p':
            self.paragraph += 1
            loc = dict(kind='paragraph', paragraph=self.paragraph)
        elif tag in ('td', 'th') and table_frame and table_frame['row']:
            table_frame['column'] += 1
            loc = dict(kind='table_cell', table=table_frame['table_index'],
                       row=table_frame['row'], column=table_frame['column'])
        siblings = self.stack[-1]['children'] if self.stack else self.counts
        siblings[tag] = siblings.get(tag, 0) + 1
        path = (parent['path'] if parent else '') + f'/{tag}[{siblings[tag]}]'
        frame = dict(tag=tag, noise=noise, path=path, children={}, text=[], links=[], loc=loc)
        if tag == 'table':
            frame.update(table_index=self.table, row=0, column=0)
        if tag == 'a' and not noise and attributes.get('href'):
            target = clean_url(urljoin(self.url, attributes['href']))
            self.links.append(target)
            for block in reversed(self.stack):
                if block['tag'] in BLOCK_TAGS:
                    block['links'].append(target)
                    break
        if tag not in VOID_TAGS:
            self.stack.append(frame)
        if tag == 'br':
            self.handle_data(' ')

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID_TAGS:
            self.handle_endtag(tag)

    def handle_data(self, data):
        if self.stack and not self.stack[-1]['noise']:
            for frame in self.stack:
                if frame['tag'] in BLOCK_TAGS or frame['tag'] == 'title':
                    frame['text'].append(data)

    def handle_endtag(self, tag):
        index = next((i for i in range(len(self.stack) - 1, -1, -1)
                      if self.stack[i]['tag'] == tag), None)
        if index is None:
            return
        for frame in reversed(self.stack[index:]):
            self._finish(frame)
        del self.stack[index:]

    def _finish(self, frame):
        tag = frame['tag']
        if frame['noise']:
            return
        text = re.sub(r'\s+', ' ', ''.join(frame['text'])).strip()
        if tag == 'title':
            self.title_parts.append(text)
            if re.search(r'\b(?:notice|announcement)\b|通告|公告', text, re.I):
                self.is_notice = True
        if tag not in BLOCK_TAGS or not text or STAMP.match(text):
            return
        if re.fullmatch('h[1-6]', tag):
            level = int(tag[1])
            self.headings = {k: v for k, v in self.headings.items() if k < level}
            self.headings[level] = text
            if re.search(r'\b(?:notice|announcement)\b|通告|公告', text, re.I):
                self.is_notice = True
        hierarchy = ' / '.join(self.headings[k] for k in sorted(self.headings))
        semantic = hierarchy + '|' + tag
        ordinal = self.ordinals.get(semantic, 0) + 1
        self.ordinals[semantic] = ordinal
        key = semantic + f'|{ordinal}'
        normalized = text + ''.join('|href=' + target for target in frame['links'])
        self.sections.append(dict(key=key, group=semantic, heading=hierarchy, text=text,
            fingerprint=hashlib.sha256(normalized.encode()).hexdigest(),
            locator=frame['loc'] or dict(kind='dom_path', path=frame['path'])))

    def finish(self):
        for frame in reversed(self.stack):
            self._finish(frame)
        self.stack.clear()


def extract_html(body: bytes, url: str) -> dict:
    parser = Blocks(url)
    parser.feed(body.decode('utf-8', errors='replace'))
    parser.close()
    parser.finish()
    section_hashes = {s['key']: s['fingerprint'] for s in parser.sections}
    revision = hashlib.sha256(json.dumps(section_hashes, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return dict(sections=parser.sections, section_hashes=section_hashes, revision=revision,
        links=parser.links, is_notice=parser.is_notice, published_at=parser.published_at,
        effective_at=parser.effective_at)
