"""Pure full-body extraction and offline rendering; never performs network IO.

js_content is the WeChat source boundary. lxml handles ordinary HTML optional
end tags; vendored html2text preserves Markdown structure rather than flattening
the article into a title. Asset IDs preserve source positions, including missing
and repeated images. Completeness describes the snapshot, not adopted binaries.
"""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
from html import escape
from pathlib import PurePosixPath
import re
from urllib.parse import urlsplit, parse_qsl
from lxml import html as dom
from .contracts import safe_url
from .vendor.wechat.html2text import HTML2Text

_TAGS=frozenset('div section span p h1 h2 h3 h4 h5 h6 a img br hr pre code ul ol li blockquote table thead tbody tfoot tr th td strong b em i u s figure figcaption sup sub'.split())
_DROP=frozenset(('script','style','noscript','template','form','input','button','select','textarea','svg','math','object','embed','iframe','video','audio','source'))
_MIMES={'png':'image/png','jpeg':'image/jpeg','jpg':'image/jpeg','gif':'image/gif','webp':'image/webp'}

def validate_asset_paths(asset_paths):
    if type(asset_paths) is not dict:raise ValueError('asset_paths_invalid')
    for key,path in asset_paths.items():
        if (type(key) is not str or type(path) is not str or not path or not path.isascii()
                or any(c in path for c in '\\:?#%') or any(ord(c)<33 or ord(c)==127 for c in path)
                or path.startswith('/') or any(p in ('','..','.') for p in path.split('/'))
                or PurePosixPath(path).is_absolute()):raise ValueError('asset_path_unsafe')
    return asset_paths

def _source_url(value):
    if not isinstance(value,str):return None
    try:
        p=safe_url(value,ephemeral=True)
        if p.scheme!='https' or p.hostname not in ('mmbiz.qpic.cn','mmbiz.qlogo.cn'):return None
        return value
    except ValueError:return None

def _mime(url):
    if not url:return None
    p=urlsplit(url);formats=[v for k,v in parse_qsl(p.query) if k=='wx_fmt']
    if len(formats)==1 and formats[0] in _MIMES:return _MIMES[formats[0]]
    return _MIMES.get(p.path.rsplit('.',1)[-1].lower())

def _clean_body(body):
    for node in list(body.iterdescendants()):
        tag=node.tag if isinstance(node.tag,str) else ''
        if tag in _DROP:node.drop_tree();continue
        if tag not in _TAGS:node.drop_tag();continue
        keep={'href'} if tag=='a' else {'src','alt','data-asset-id'} if tag=='img' else {'colspan','rowspan'} if tag in ('td','th') else set()
        for attr in list(node.attrib):
            if attr not in keep:del node.attrib[attr]
        if tag=='a':
            try:
                p=safe_url(node.get('href',''))
                if p.scheme!='https':del node.attrib['href']
            except ValueError:node.attrib.pop('href',None)
    body.attrib.clear()

def parse_original(raw,source_id):
    from .providers.wechat import PAGE_LIMIT,_identity,_check_identity,_metadata,_TIME
    if type(raw) is not bytes or not 0<len(raw)<=PAGE_LIMIT:raise ValueError('wechat_snapshot_invalid')
    try:
        text=raw.decode('utf-8-sig')
        if not re.match(r'\s*(?:<!doctype\s+html\b|<html\b)',text,re.I) or not re.search(r'</body\s*>\s*</html\s*>\s*$',text,re.I):raise ValueError('wechat_snapshot_truncated')
        if len(re.findall(r'<body(?:\s[^>]*)?>',text,re.I))!=1 or len(re.findall(r'<html(?:\s[^>]*)?>',text,re.I))!=1:raise ValueError('wechat_snapshot_ambiguous')
        parser=dom.HTMLParser(no_network=True,remove_comments=True)
        tree=dom.document_fromstring(text,parser=parser)
        # HTML recovery is useful for optional closing tags, but libxml2 can
        # also return a truncated tree after hitting its resource/depth limit.
        # Keep the original wire bytes at the host; never label this tree full.
        if any(error.type_name=='ERR_RESOURCE_LIMIT' for error in parser.error_log):
            raise ValueError('wechat_parser_resource_limit')
        if any(error.level_name=='FATAL' for error in parser.error_log):
            raise ValueError('wechat_parser_fatal_error')
        if tree.xpath('//*[@id="js_verify"]|//*[starts-with(@class,"weui-msg")]'):raise ValueError('wechat_challenge')
        bodies=tree.xpath('//body//*[@id="js_content"]')
        if len(bodies)!=1:raise ValueError('wechat_body_missing')
        claims=tree.xpath('//head/meta[@property="og:url"]/@content|//head/link[contains(concat(" ",normalize-space(@rel)," ")," canonical ")]/@href')
        canonical=('https://mp.weixin.qq.com/s/'+source_id if ':' not in source_id else None)
        if canonical is None:
            fields=source_id.split(':')
            if len(fields)!=4:raise ValueError('wechat_identity_invalid')
            from urllib.parse import urlencode
            canonical='https://mp.weixin.qq.com/s?'+urlencode(list(zip(('__biz','mid','idx','sn'),fields)))
        _check_identity(canonical,source_id,claims)
        body=deepcopy(bodies[0]);assets=[]
        for index,image in enumerate(body.xpath('.//img'),1):
            asset_id=f'image_{index:03d}';url=_source_url(image.get('data-src') or image.get('src'))
            assets.append(dict(asset_id=asset_id,candidate_id=asset_id,position=index,kind='image',role='content',url=url,mime=_mime(url),alt=image.get('alt') or ''))
            image.attrib.clear();image.set('src',asset_id);image.set('data-asset-id',asset_id);image.set('alt',assets[-1]['alt'])
        embeds=body.xpath('.//iframe|.//video|.//audio|.//mpvoice|.//mpvideo')
        unresolved=[]
        for index,node in enumerate(embeds,1):
            missing_id=f'embedded_{index:03d}';unresolved.append(missing_id)
            replacement=dom.Element('span');replacement.text='[missing '+missing_id+']';replacement.tail=node.tail
            if node.getparent() is not None:node.getparent().replace(node,replacement)
        embedded=len(embeds)
        backgrounds=sum('url(' in node.get('style','').lower() for node in body.iter())
        _clean_body(body)
        content=dom.tostring(body,encoding='unicode',method='html')
        if not body.text_content().strip() and not assets:raise ValueError('wechat_body_empty')
        titles=[' '.join(node.itertext()) for node in tree.xpath('//*[contains(concat(" ",normalize-space(@class)," ")," rich_media_title ")]')]
        if not titles:titles=tree.xpath('//head/meta[@property="og:title"]/@content')
        authors=tree.xpath('//head/meta[@name="author"]/@content') or [' '.join(node.itertext()) for node in tree.xpath('//*[@id="js_name"]')]
        times={m[2] for script in tree.xpath('//script/text()') for m in _TIME.finditer(script)}
        published=None
        if len(times)==1:
            try:published=datetime.fromtimestamp(int(times.pop()),timezone.utc).isoformat()
            except (ValueError,OverflowError,OSError):pass
        return dict(source='wechat',source_id=source_id,title=_metadata(titles),author=_metadata(authors),published_at=published,
                    body_html=content,assets=assets,embedded_media_count=embedded,background_media_count=backgrounds,
                    unresolved_embedded_ids=unresolved,source_snapshot_sha256=hashlib.sha256(raw).hexdigest())
    except (UnicodeError,RecursionError) as exc:raise ValueError('wechat_snapshot_invalid') from exc

def to_markdown(parsed):
    converter=HTML2Text();converter.body_width=0;converter.unicode_snob=True;converter.ignore_images=False;converter.inline_links=True
    title=('# '+parsed['title']+'\n\n') if parsed.get('title') else ''
    body=dom.fragment_fromstring(parsed['body_html']);tables={}
    # Markdown grids cannot retain merged cells. Keep sanitized native tables,
    # matching the Piece TABLE boundary instead of flattening their topology.
    for index,table in enumerate(body.xpath('.//table[not(ancestor::table)]'),1):
        marker='AHTABLE'+parsed['source_snapshot_sha256']+str(index)+'END'
        tables[marker]=dom.tostring(table,encoding='unicode',method='html',with_tail=False)
        replacement=dom.Element('p');replacement.text=marker;replacement.tail=table.tail;table.getparent().replace(table,replacement)
    markdown=title+converter.handle(dom.tostring(body,encoding='unicode',method='html'))
    for marker,table in tables.items():markdown=markdown.replace(marker,table)
    return markdown

def original_completeness(raw,source_id):
    parsed=parse_original(raw,source_id);count=len(parsed['assets']);embedded=parsed['embedded_media_count']+parsed['background_media_count']
    gaps=[]
    if count:gaps.append('media_adoption_pending')
    if any(not a['url'] for a in parsed['assets']):gaps.append('image_source_unresolved')
    if embedded:gaps.append('embedded_media_unresolved')
    if parsed['background_media_count']:gaps.append('background_media_unresolved')
    if count>63:gaps.append('candidate_contract_limit')
    return dict(requested_scope='single_public_article_snapshot',required=['text']+(['media'] if count or embedded else []),
        text=dict(status='complete',expected=1,observed=1),
        media=dict(status='partial' if count or embedded else 'unknown',expected=None if embedded else count or None,observed=None),
        attachments=dict(status='unknown',expected=None,observed=None),source_snapshot_sha256=parsed['source_snapshot_sha256'],missing_reasons=gaps)

def render_offline(parsed,asset_paths):
    validate_asset_paths(asset_paths);body=dom.fragment_fromstring(parsed['body_html']);missing=list(parsed['unresolved_embedded_ids'])
    for image in body.xpath('.//img'):
        asset_id=image.get('data-asset-id')
        if asset_id in asset_paths:image.set('src',asset_paths[asset_id]);image.attrib.pop('data-asset-id',None)
        else:
            missing.append(asset_id);replacement=dom.Element('span');replacement.set('class','missing-asset');replacement.text='[missing '+asset_id+']';replacement.tail=image.tail;image.getparent().replace(image,replacement)
    content=dom.tostring(body,encoding='unicode',method='html')
    csp="default-src 'none'; img-src 'self'; media-src 'self'; style-src 'none'; base-uri 'none'; form-action 'none'"
    return dict(html='<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="'+escape(csp,quote=True)+'"><title>'+escape(parsed.get('title') or 'WeChat')+'</title></head><body>'+content+'</body></html>',
                missing_asset_ids=missing)
