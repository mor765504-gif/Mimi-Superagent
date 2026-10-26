"""Read existing Bilibili Markdown digest/reports artifacts without running jobs.

Supported input is the original video URL in a Markdown link/heading plus its
following digest prose. Text and key-point bullets are preserved as supplied;
authors/publication/fetch times remain unknown unless a structured export
explicitly provides them. JSON {items:[{bvid,url,title,author,published_at,
summary,points}],fetched_at,as_of} is the explicit controlled-export contract.
This module imports neither the comment writer nor the external video app.
"""
from datetime import datetime, timezone
from pathlib import Path
import json
import re

from adapters.ai_daily.ui26_feed import project_item, safe_url

VIDEO = re.compile(r'https?://(?:www\.)?bilibili\.com/video/(BV[0-9A-Za-z]+)(?:[/?#][^\s)<>]*)?')
LINK = re.compile(r'\[([^\]]+)\]\((https?://[^\s)]+)\)')


def video_key(url):
    match = VIDEO.fullmatch(safe_url(url))
    if not match:
        raise ValueError('original Bilibili BV video URL required; resolve short links upstream')
    return match.group(1)


def project_records(records, *, fetched_at=None, as_of=None, runtime_version):
    items = {}
    for record in records:
        key = video_key(record['url'])
        if record.get('bvid') and record['bvid'] != key:
            raise ValueError('Bilibili native ID disagrees with original URL')
        # URL tracking/timestamp parameters do not change video identity.
        url = record['url']
        item = project_item('bilibili', key, title=record.get('title'), url=url,
                            author=record.get('author'), published_at=record.get('published_at'),
                            summary=record.get('summary'), points=record.get('points'),
                            fetched_at=fetched_at, as_of=as_of,
                            provenance={'reader': 'bilibili.artifact', 'mode': 'artifact',
                                        'runtime_version': runtime_version, 'original_url': record['url']})
        items[item['content_id']] = item
    return list(items.values())


def parse_markdown(text):
    records, current = [], None
    for line in text.splitlines():
        links = [(title, url) for title, url in LINK.findall(line) if VIDEO.fullmatch(url)]
        bare = VIDEO.search(line)
        if links or bare:
            title, url = links[0] if links else ('', bare.group(0).rstrip('.,，。'))
            current = {'title': title, 'url': url, 'summary': '', 'points': []}
            records.append(current)
        elif current and line.strip():
            if line.lstrip().startswith(('- ', '* ')):
                current['points'].append(line.lstrip()[2:].strip())
            elif not line.lstrip().startswith('#'):
                current['summary'] += ('\n' if current['summary'] else '') + line.strip()
            else:
                current = None
    if not records and text.strip():
        raise ValueError('no supported original Bilibili source records')
    return records


class BiliArtifactProvider:
    def __init__(self, path, *, runtime_version):
        if not runtime_version or not runtime_version.strip():
            raise ValueError('explicit Bilibili runtime version required')
        self.path, self.runtime_version = Path(path), runtime_version

    def read(self):
        text = self.path.read_text(encoding='utf-8')
        as_of = datetime.fromtimestamp(self.path.stat().st_mtime, timezone.utc).isoformat()
        if self.path.suffix.lower() == '.json':
            data = json.loads(text)
            # Only an explicit producer-exported fetch time can mean fresh.
            records, fetched_at = data['items'], data.get('fetched_at')
            as_of = data.get('as_of') or as_of
        else:
            records, fetched_at = parse_markdown(text), None
        return {'items': project_records(records, fetched_at=fetched_at, as_of=as_of,
                                         runtime_version=self.runtime_version),
                'fetched_at': fetched_at, 'as_of': as_of}
