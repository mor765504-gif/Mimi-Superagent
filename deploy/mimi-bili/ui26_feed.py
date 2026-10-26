"""Read existing Bilibili Markdown digest/reports artifacts without running jobs.

Pinned bili_job.sections() input uses separate ## title, - 作者：, - 链接：
fields. Cumulative reports reference digests, read only within an explicitly
configured artifact_root. Report timestamps are job times, not publication or
fetch times. Inline links remain supported. Text/points are kept as supplied.
JSON {items:[{bvid,url,title,author,published_at,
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
REPORT_DIGEST = re.compile(r'^- 看过：[^\n]*摘要：`([^`\n]+)`\s*$', re.M)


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
                            fetched_at=fetched_at, as_of=record.get('_as_of', as_of),
                            provenance={'reader': 'bilibili.artifact', 'mode': 'artifact',
                                        'runtime_version': runtime_version, 'original_url': record['url'],
                                        **record.get('_artifact_provenance', {})})
        items[item['content_id']] = item
    return list(items.values())


def parse_markdown(text):
    # Match the pinned producer's sections() boundaries and metadata, rather
    # than treating its separate URL line as a new untitled record. URLs inside
    # transcript prose must not become additional videos.
    records = []
    for chunk in re.split(r'^## ', text, flags=re.M)[1:]:
        url = re.search(r'- 链接：(\S+)', chunk)
        if not url:
            continue
        author = re.search(r'- 作者：(.+)', chunk)
        summary, points = [], []
        for line in chunk.splitlines()[1:]:
            stripped = line.strip()
            if not stripped or re.match(r'- (?:作者|链接)：', stripped) or re.fullmatch(r'字幕段：\d+', stripped):
                continue
            if stripped.startswith(('- ', '* ')):
                points.append(stripped[2:].strip())
            else:
                summary.append(stripped)
        records.append({'title': chunk.splitlines()[0].strip(),
                        'author': author.group(1).strip() if author else None,
                        'url': url.group(1), 'summary': '\n'.join(summary), 'points': points})
    if records:
        return records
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
    def __init__(self, path, *, runtime_version, artifact_root=None):
        if not runtime_version or not runtime_version.strip():
            raise ValueError('explicit Bilibili runtime version required')
        self.path, self.runtime_version = Path(path), runtime_version
        self.artifact_root = Path(artifact_root).resolve() if artifact_root else None

    def _inside_root(self, path):
        if self.artifact_root is None:
            raise ValueError('explicit Bilibili artifact root required for report references')
        resolved = path.resolve()
        try:
            resolved.relative_to(self.artifact_root)
        except ValueError:
            raise ValueError('Bilibili digest reference escapes configured artifact root') from None
        return resolved

    def _artifact_name(self, path):
        return str(path.resolve().relative_to(self.artifact_root)) if self.artifact_root else path.name

    @staticmethod
    def _as_of(path):
        return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()

    def read(self):
        path = self._inside_root(self.path) if self.artifact_root else self.path
        text = path.read_text(encoding='utf-8')
        as_of = self._as_of(path)
        if self.path.suffix.lower() == '.json':
            data = json.loads(text)
            # Only an explicit producer-exported fetch time can mean fresh.
            records, fetched_at = data['items'], data.get('fetched_at')
            as_of = data.get('as_of') or as_of
        else:
            references = REPORT_DIGEST.findall(text)
            fetched_at = None
            if references:
                records = []
                for reference in references:
                    if '://' in reference:
                        raise ValueError('Bilibili digest reference must be a local artifact')
                    digest = Path(reference)
                    digest = self._inside_root(digest if digest.is_absolute() else path.parent / digest)
                    digest_records = parse_markdown(digest.read_text(encoding='utf-8'))
                    for record in digest_records:
                        record['_as_of'] = self._as_of(digest)
                        record['_artifact_provenance'] = {'artifact': self._artifact_name(digest),
                                                          'report': self._artifact_name(path)}
                    # The producer appends rounds chronologically. Later rounds
                    # replace older details by BV identity, never by title/index.
                    records.extend(digest_records)
                as_of = min((r['_as_of'] for r in records), default=as_of)
            else:
                records = parse_markdown(text)
                for record in records:
                    record['_artifact_provenance'] = {'artifact': self._artifact_name(path)}
        return {'items': project_records(records, fetched_at=fetched_at, as_of=as_of,
                                         runtime_version=self.runtime_version),
                'fetched_at': fetched_at, 'as_of': as_of}
