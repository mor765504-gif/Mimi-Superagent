"""Full source text and actual FxEmbed article rendering; no platform network."""
from copy import deepcopy
from html import escape
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import time
from urllib.parse import urlsplit,parse_qsl
from lxml import html as dom
from .contracts import safe_url
from .wechat_content import validate_asset_paths,_clean_body
from .vendor.wechat.html2text import HTML2Text

MAX_INPUT=2*1024*1024
MAX_OUTPUT=4*1024*1024
_ID=re.compile(r'[1-9][0-9]{0,19}\Z')
_IMAGE={'jpg':'image/jpeg','jpeg':'image/jpeg','png':'image/png','gif':'image/gif','webp':'image/webp'}
_BLOCKS={'header-one','header-two','blockquote','ordered-list-item','unordered-list-item','unstyled','atomic'}

def _json(raw):
    from .providers.x import _unique_object
    if type(raw) is not bytes or not 0<len(raw)<=MAX_INPUT:raise ValueError('x_snapshot_limit')
    return json.loads(raw.decode('utf-8-sig'),object_pairs_hook=_unique_object,
        parse_constant=lambda _:(_ for _ in ()).throw(ValueError('x_snapshot_invalid')))

def source_image(url):
    if not isinstance(url,str):return None,None
    try:
        p=safe_url(url,ephemeral=True)
        if p.scheme!='https' or p.hostname!='pbs.twimg.com' or p.port not in (None,443):return None,None
        format=dict(parse_qsl(p.query)).get('format') or p.path.rsplit('.',1)[-1].lower()
        return url,_IMAGE.get(format)
    except ValueError:return None,None

def _images(post):
    assets=[];gaps=[]
    rows=post.get('mediaDetails')
    if rows is not None and not isinstance(rows,list):gaps.append('media_schema_unrecognized');rows=[]
    if rows is None:
        media=post.get('media')
        rows=media.get('photos') if isinstance(media,dict) else post.get('photos')
        if rows is not None and not isinstance(rows,list):gaps.append('media_schema_unrecognized');rows=[]
        if rows is None:gaps.append('media_schema_missing')
    for index,row in enumerate(rows or [],1):
        row=row if isinstance(row,dict) else {}
        kind=row.get('type','photo')
        if kind in ('video','animated_gif'):
            assets.append(dict(asset_id=f'video_{index}',candidate_id=f'video_{index}',position=index,kind='video',role='content',url=None,mime='video/mp4'))
            gaps.append('video_backend_required');continue
        if kind!='photo':gaps.append('media_schema_unrecognized');continue
        url,mime=source_image(row.get('media_url_https') or row.get('url'))
        assets.append(dict(asset_id=f'photo_{index}',candidate_id=f'photo_{index}',position=index,kind='image',role='content',url=url,mime=mime))
    if not assets and post.get('video'):
        assets.append(dict(asset_id='video_1',candidate_id='video_1',position=1,kind='video',role='content',url=None,mime='video/mp4'));gaps.append('video_backend_required')
    media=post.get('media')
    if isinstance(media,dict) and media.get('videos'):
        if isinstance(media['videos'],list):
            for index,row in enumerate(media['videos'],1):
                assets.append(dict(asset_id=f'media_video_{index}',candidate_id=f'media_video_{index}',position=index,kind='video',role='content',url=None,mime='video/mp4'))
            gaps.append('video_backend_required')
        else:gaps.append('media_schema_unrecognized')
    return assets,gaps

def _article(value,status_id,assets,gaps):
    if not isinstance(value,dict):gaps.append('article_schema_unrecognized');return None
    result=value.get('article_results',{}).get('result') if isinstance(value.get('article_results'),dict) else value
    if not isinstance(result,dict):gaps.append('article_body_missing');return None
    article_id=str(result.get('rest_id') or result.get('id') or '')
    if not _ID.fullmatch(article_id):gaps.append('article_identity_unverified')
    content=result.get('content_state') or result.get('content')
    if not isinstance(content,dict) or not isinstance(content.get('blocks'),list) or not isinstance(content.get('entityMap'),list):
        gaps.append('article_body_missing');content=None
    elif len(content['blocks'])>4096:
        raise ValueError('article_structure_limit')
    else:
        for block in content['blocks']:
            if not isinstance(block,dict) or not isinstance(block.get('text'),str) or not isinstance(block.get('data',{}),dict):raise ValueError('article_block_invalid')
            block.setdefault('data',{});block.setdefault('inlineStyleRanges',[]);block.setdefault('entityRanges',[])
            if any(not isinstance(block[name],list) for name in ('inlineStyleRanges','entityRanges')):raise ValueError('article_ranges_invalid')
            if block.get('type') not in _BLOCKS:gaps.append('article_block_type_unrecognized')
        if sum(len(b['entityRanges'])+len(b['inlineStyleRanges']) for b in content['blocks'])>10000:raise ValueError('article_structure_limit')
    media=result.get('media_entities',[])
    if not isinstance(media,list):gaps.append('article_media_schema_unrecognized');media=[]
    for index,row in enumerate(media,1):
        info=row.get('media_info') if isinstance(row,dict) else None
        if isinstance(info,dict) and info.get('__typename')=='ApiVideo':
            assets.append(dict(asset_id=f'article_video_{index}',candidate_id=f'article_video_{index}',position=index,kind='video',role='content',url=None,mime='video/mp4'))
            gaps.append('video_backend_required');continue
        url,mime=source_image(info.get('original_img_url') if isinstance(info,dict) else None)
        assets.append(dict(asset_id=f'article_image_{index}',candidate_id=f'article_image_{index}',position=index,kind='image',role='content',url=url,mime=mime))
    cover=result.get('cover_media');has_cover=cover is not None
    if has_cover:
        info=cover.get('media_info') if isinstance(cover,dict) else None
        url,mime=source_image(info.get('original_img_url') if isinstance(info,dict) else None)
        assets.append(dict(asset_id='article_cover',candidate_id='article_cover',position=0,kind='image',role='cover',url=url,mime=mime))
    return dict(article_id=article_id or None,carrier_status_id=status_id,title=result.get('title'),content=content,media_entities=media,has_cover=has_cover)

def parse_original(raw,source_id):
    from .providers.x import _oembed_details
    if not isinstance(source_id,str) or not _ID.fullmatch(source_id):raise ValueError('x_status_id_required')
    data=_json(raw);gaps=[];assets=[];article=None;quote=None;quote_id=None
    if isinstance(data,dict) and data.get('type')=='rich':
        author,_=_oembed_details(data,source_id)
        parser=dom.HTMLParser(no_network=True,remove_comments=True)
        tree=dom.fragment_fromstring(data['html'],create_parent='div',parser=parser)
        if any(e.level_name=='FATAL' or e.type_name=='ERR_RESOURCE_LIMIT' for e in parser.error_log):raise ValueError('x_embed_parser_limit')
        paragraphs=tree.xpath('.//blockquote/p')
        body=''.join(dom.tostring(p,encoding='unicode',with_tail=False) for p in paragraphs)
        text='\n'.join(p.text_content() for p in paragraphs)
        source_kind='oembed';gaps.append('embed_media_unverified')
    else:
        post=data.get('tweet') if isinstance(data,dict) and 'tweet' in data else data
        if not isinstance(post,dict) or str(post.get('id_str') or post.get('id'))!=source_id or any(k in post for k in ('error','errors')):raise ValueError('x_identity_mismatch')
        if post.get('__typename') not in (None,'Tweet'):raise ValueError('x_source_unavailable')
        user=post.get('user') or post.get('author')
        if not isinstance(user,dict) or not isinstance(user.get('screen_name'),str) or not re.fullmatch(r'[A-Za-z0-9_]{1,15}',user['screen_name']) or user.get('protected',False) is not False:raise ValueError('x_source_unavailable')
        author=user['screen_name'];text=post.get('full_text') if isinstance(post.get('full_text'),str) else post.get('text')
        note=post.get('note_tweet')
        if note is not None:
            result=note.get('note_tweet_results',{}).get('result') if isinstance(note,dict) and isinstance(note.get('note_tweet_results'),dict) else None
            if isinstance(result,dict) and isinstance(result.get('text'),str):text=result['text']
            else:gaps.append('long_text_source_missing')
        if not isinstance(text,str):raise ValueError('x_text_schema_unrecognized')
        body='<p>'+escape(text).replace('\n','<br>')+'</p>'
        source_kind='structured';assets,image_gaps=_images(post);gaps.extend(image_gaps)
        if 'article' in post:article=_article(post['article'],source_id,assets,gaps)
        quoted=post.get('quoted_tweet') or post.get('quote')
        quote_id=post.get('quoted_tweet_id_str')
        if isinstance(quoted,dict):
            quote_id=str(quoted.get('id_str') or quoted.get('id') or quote_id or '')
            full=quoted.get('full_text') if isinstance(quoted.get('full_text'),str) else quoted.get('text')
            if 'note_tweet' in quoted:
                n=quoted['note_tweet'];r=n.get('note_tweet_results',{}).get('result') if isinstance(n,dict) and isinstance(n.get('note_tweet_results'),dict) else None
                full=r.get('text') if isinstance(r,dict) else None
            if _ID.fullmatch(quote_id) and isinstance(full,str) and quoted.get('__typename') not in ('TweetTombstone',):
                quote=dict(status_id=quote_id,text=full,scope='text_snapshot')
                quote_assets,quote_gaps=_images(quoted);gaps.extend(quote_gaps)
                for a in quote_assets:a['asset_id']='quote_'+a['asset_id'];a['candidate_id']=a['asset_id'];assets.append(a)
            else:gaps.append('quote_body_missing')
        elif quoted is not None or quote_id:gaps.append('quote_body_missing')
        if post.get('isTruncated') is True:gaps.append('source_text_truncated')
    if not text.strip() and not assets and not article:raise ValueError('x_empty_snapshot')
    return dict(source='x',source_id=source_id,status_id=source_id,author=author,text=text,body_html=body,
        article=article,quote=quote,quote_reference=quote_id,thread_scope='single_post',assets=assets,
        source_kind=source_kind,missing_reasons=list(dict.fromkeys(gaps)),source_snapshot_sha256=hashlib.sha256(raw).hexdigest())

def render_article(article,assets,*,deadline=None,node_binary=None):
    if article is None or article['content'] is None:return ''
    timeout=5.0
    if deadline is not None:
        if type(deadline) not in (int,float):raise ValueError('article_deadline_invalid')
        timeout=min(timeout,deadline-time.monotonic())
    if timeout<=0:raise ValueError('article_renderer_deadline')
    executable=node_binary or shutil.which('node')
    if not executable:raise ValueError('article_renderer_unavailable')
    photo_map={a['url']:a['asset_id'] for a in assets if a['url'] and a['kind']=='image'}
    payload=json.dumps(dict(content=article['content'],media_entities=article['media_entities'],photo_map=photo_map)).encode()
    if len(payload)>MAX_INPUT:raise ValueError('article_input_limit')
    try:
        result=subprocess.run([executable,'--max-old-space-size=64',str(Path(__file__).parent/'vendor/x/driver.mjs')],input=payload,
            stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout,check=False)
        if result.returncode or len(result.stdout)>MAX_OUTPUT:raise ValueError('article_renderer_failed')
        output=json.loads(result.stdout)
        if output.get('wasTruncated') is not False or not isinstance(output.get('html'),str):raise ValueError('article_renderer_truncated')
        return output['html']
    except (OSError,subprocess.TimeoutExpired,UnicodeError,json.JSONDecodeError) as exc:raise ValueError('article_renderer_failed') from exc

def _body(parsed,*,deadline=None):
    body=parsed['body_html']
    if parsed['quote']:
        body+='<blockquote>'+escape(parsed['quote']['text']).replace('\n','<br>')
        for a in parsed['assets']:
            if a['asset_id'].startswith('quote_') and a['kind']=='image':body+='<img src="'+a['asset_id']+'" alt="'+a['asset_id']+'">'
        body+='</blockquote>'
    if parsed['quote_reference'] and not parsed['quote']:body+='<p>[Quoted post reference only; body not acquired]</p>'
    if parsed['article']:
        body+='<h2>'+escape(parsed['article']['title'] or 'Article')+'</h2>'
        if parsed['article'].get('has_cover'):body+='<img src="article_cover" alt="Article cover">'
        body+=render_article(parsed['article'],parsed['assets'],deadline=deadline) if parsed['article']['content'] else '<p>[Article body not acquired]</p>'
    # Post photos are not inserted by the article renderer; preserve their order.
    for a in parsed['assets']:
        if not a['asset_id'].startswith(('article_','quote_')):body+=('<img src="'+a['asset_id']+'" alt="'+a['asset_id']+'">') if a['kind']=='image' else '<p>[Video requires media backend]</p>'
    body+='<p>Scope: single post; quoted content only when included in the source snapshot.</p>'
    parser=dom.HTMLParser(no_network=True,remove_comments=True)
    tree=dom.fragment_fromstring(body,create_parent='div',parser=parser)
    if any(e.level_name=='FATAL' or e.type_name=='ERR_RESOURCE_LIMIT' for e in parser.error_log):raise ValueError('x_render_parser_limit')
    _clean_body(tree)
    return tree

def to_markdown(parsed,*,deadline=None):
    converter=HTML2Text();converter.body_width=0;converter.unicode_snob=True
    md=converter.handle(dom.tostring(_body(parsed,deadline=deadline),encoding='unicode'))
    return re.sub(r'<(?=[/!?A-Za-z])','&lt;',md)

def original_completeness(raw,source_id):
    p=parse_original(raw,source_id);assets=p['assets'];gaps=list(p['missing_reasons'])
    if assets:gaps.append('media_adoption_pending')
    if any(not a['url'] or not a['mime'] for a in assets):gaps.append('media_source_unresolved')
    if len(assets)>63:gaps.append('candidate_contract_limit')
    text_gaps=[s for s in gaps if s.startswith(('article_','quote_','long_text_','source_text_'))]
    unknown_media=p['source_kind']=='oembed' or any('schema' in s for s in gaps)
    observed=1+int(bool(p['quote']))+int(bool(p['article'] and p['article']['content']))
    return dict(requested_scope='single_public_embed_snapshot' if p['source_kind']=='oembed' else 'single_public_post_snapshot',
        required=['text']+(['media'] if assets or unknown_media else []),
        text=dict(status='partial' if text_gaps else 'complete',expected=None if text_gaps else observed,observed=observed),
        media=dict(status='partial' if assets or unknown_media else 'unknown',expected=None if unknown_media else len(assets) or None,observed=None),
        attachments=dict(status='unknown',expected=None,observed=None),source_snapshot_sha256=p['source_snapshot_sha256'],missing_reasons=list(dict.fromkeys(gaps)))

def render_offline(parsed,asset_paths,*,deadline=None):
    validate_asset_paths(asset_paths);tree=_body(parsed,deadline=deadline);missing=[];represented=set()
    for image in tree.xpath('.//img'):
        asset_id=image.get('src');path=asset_paths.get(asset_id)
        represented.add(asset_id)
        if path:image.set('src',path)
        else:
            missing.append(asset_id);node=dom.Element('span');node.text='[missing '+str(asset_id)+']';node.tail=image.tail;image.getparent().replace(image,node)
    for asset in parsed['assets']:
        if asset['asset_id'] in represented:continue
        path=asset_paths.get(asset['asset_id'])
        node=dom.Element('video' if asset['kind']=='video' and path else 'img' if path else 'p')
        if path:
            node.set('src',path)
            if asset['kind']=='video':node.set('controls','')
        else:missing.append(asset['asset_id']);node.text='[missing '+asset['asset_id']+']'
        tree.append(node)
    csp="default-src 'none'; img-src 'self'; media-src 'self'; base-uri 'none'; form-action 'none'"
    return dict(html='<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="'+escape(csp,quote=True)+'"></head><body>'+dom.tostring(tree,encoding='unicode')+'</body></html>',missing_asset_ids=missing)
