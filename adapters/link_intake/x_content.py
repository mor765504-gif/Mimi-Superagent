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
_ASSET_ID=re.compile(r'[A-Za-z0-9_-]{1,128}\Z')

def _safe_link(value):
    if not isinstance(value,str):return None
    try:
        p=safe_url(value)
        return value if p.scheme=='https' else None
    except ValueError:return None

def _safe_video(value):
    if not isinstance(value,str):return False
    try:
        p=safe_url(value,ephemeral=True)
        return p.scheme=='https' and p.hostname=='video.twimg.com' and p.port in (None,443)
    except ValueError:return False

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
            media_id=str(row.get('id_str') or row.get('id') or '')
            assets.append(dict(asset_id=f'video_{index}',candidate_id=f'video_{index}',position=index,kind='video',role='content',url=None,mime='video/mp4',
                media_id=media_id if re.fullmatch(r'[0-9]{1,32}',media_id) else None))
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
    local=[]
    def gap(reason):local.append(reason)
    if not isinstance(value,dict):gaps.append('article_schema_unrecognized');return None
    result=value.get('article_results',{}).get('result') if isinstance(value.get('article_results'),dict) else value
    if not isinstance(result,dict):gaps.append('article_body_missing');return None
    article_id=str(result.get('rest_id') or result.get('id') or '')
    if not _ID.fullmatch(article_id):gap('article_identity_unverified')
    title=result.get('title')
    if title is not None and not isinstance(title,str):title=None;gap('article_title_unrecognized')
    content=result.get('content_state') or result.get('content')
    if not isinstance(content,dict) or not isinstance(content.get('blocks'),list) or not isinstance(content.get('entityMap'),list):
        gap('article_body_missing');content=None
    elif len(content['blocks'])>4096:
        raise ValueError('article_structure_limit')
    else:
        content=deepcopy(content)
        if not content['blocks']:gap('article_body_empty')
        for block in content['blocks']:
            if not isinstance(block,dict) or not isinstance(block.get('text'),str) or not isinstance(block.get('data',{}),dict):raise ValueError('article_block_invalid')
            block.setdefault('data',{});block.setdefault('inlineStyleRanges',[]);block.setdefault('entityRanges',[])
            if any(not isinstance(block[name],list) for name in ('inlineStyleRanges','entityRanges')):raise ValueError('article_ranges_invalid')
            if block.get('type') not in _BLOCKS:gap('article_block_type_unrecognized')
        if sum(len(b['entityRanges'])+len(b['inlineStyleRanges']) for b in content['blocks'])>10000:raise ValueError('article_structure_limit')
    media=result.get('media_entities',[])
    if not isinstance(media,list):gap('article_media_schema_unrecognized');media=[]
    projected=[];media_ids=set();media_map={}
    for index,row in enumerate(media,1):
        info=row.get('media_info') if isinstance(row,dict) else None
        raw_media_id=row.get('media_id') if isinstance(row,dict) else None
        media_id=str(raw_media_id) if type(raw_media_id) in (str,int) else ''
        valid_id=bool(_ASSET_ID.fullmatch(media_id)) and media_id not in media_ids
        if not valid_id:gap('article_media_schema_unrecognized')
        if not isinstance(info,dict) or info.get('__typename') not in ('ApiImage','ApiVideo'):gap('article_media_schema_unrecognized')
        if isinstance(info,dict) and info.get('__typename')=='ApiVideo':
            asset_id=f'article_video_{index}'
            assets.append(dict(asset_id=asset_id,candidate_id=asset_id,position=index,kind='video',role='content',url=None,mime='video/mp4'))
            variants=info.get('variants')
            if variants is None and isinstance(info.get('video_info'),dict):variants=info['video_info'].get('variants')
            urls=[v.get('url') for v in variants if isinstance(v,dict)] if isinstance(variants,list) else []
            if info.get('media_url_https') is not None:urls.append(info['media_url_https'])
            if not urls or any(not _safe_video(u) for u in urls):gap('article_media_source_unresolved')
            gaps.append('video_backend_required')
            projection={'__typename':'ApiVideo','variants':[{'url':asset_id}],'media_url_https':asset_id}
        else:
            asset_id=f'article_image_{index}'
            url,mime=source_image(info.get('original_img_url') if isinstance(info,dict) else None)
            assets.append(dict(asset_id=asset_id,candidate_id=asset_id,position=index,kind='image',role='content',url=url,mime=mime))
            if not url or not mime:gap('article_media_source_unresolved')
            projection={'__typename':'ApiImage','original_img_url':asset_id}
        if valid_id:
            media_ids.add(media_id);media_map[media_id]=asset_id
            projected.append({'media_id':media_id,'media_info':projection})
    if content is not None:
        entities={};safe_entities=[]
        for entry in content['entityMap']:
            key=str(entry.get('key','')) if isinstance(entry,dict) else ''
            entity=entry.get('value') if isinstance(entry,dict) else None
            if not re.fullmatch(r'[0-9]{1,8}',key) or key in entities or not isinstance(entity,dict) or not isinstance(entity.get('data'),dict):
                gap('article_entity_schema_unrecognized');continue
            kind=entity.get('type');data=entity['data'];clean=None
            if kind=='MEDIA':
                items=data.get('mediaItems')
                if isinstance(items,list) and len(items)==1 and isinstance(items[0],dict) and type(items[0].get('mediaId')) in (str,int) and str(items[0].get('mediaId','')) in media_ids:
                    clean={'type':kind,'data':{'mediaItems':[{'mediaId':str(items[0]['mediaId'])}]}}
                else:gap('article_entity_media_unresolved')
            elif kind=='TWEET':
                tweet_id=data.get('tweetId')
                if isinstance(tweet_id,str) and _ID.fullmatch(tweet_id):
                    clean={'type':kind,'data':{'tweetId':tweet_id}};gap('article_embedded_tweet_reference_only')
                else:gap('article_entity_reference_invalid')
            elif kind=='MARKDOWN':
                if isinstance(data.get('markdown'),str) and data['markdown'].strip():clean={'type':kind,'data':{'markdown':data['markdown']}}
                else:gap('article_entity_body_empty')
            else:gap('article_entity_unsupported')
            if clean is not None:entities[key]=clean;safe_entities.append({'key':key,'value':clean})
        content['entityMap']=safe_entities
        for block in content['blocks']:
            length=len(block['text'].encode('utf-16-le'))//2;safe_ranges=[]
            for reference in block['entityRanges']:
                if not isinstance(reference,dict) or str(reference.get('key','')) not in entities:
                    gap('article_entity_reference_missing');continue
                if any(type(reference.get(name)) is not int for name in ('offset','length')) or reference['offset']<0 or reference['length']<=0 or reference['offset']+reference['length']>length:
                    gap('article_entity_range_invalid');continue
                safe_ranges.append({'key':int(reference['key']),'offset':reference['offset'],'length':reference['length']})
            if block['type']=='atomic' and not safe_ranges:gap('article_atomic_body_unresolved')
            block['entityRanges']=safe_ranges
            styles=[]
            for style in block['inlineStyleRanges']:
                if not isinstance(style,dict) or style.get('style') not in ('Bold','Italic','Strikethrough') or any(type(style.get(n)) is not int for n in ('offset','length')) or style['offset']<0 or style['length']<0 or style['offset']+style['length']>length:
                    gap('article_style_unrecognized');continue
                styles.append({k:style[k] for k in ('offset','length','style')})
            block['inlineStyleRanges']=styles
            clean_data={}
            for field in ('mentions','urls','hashtags','cashtags'):
                if field not in block['data']:continue
                rows=block['data'][field];safe_rows=[]
                if not isinstance(rows,list):gap('article_link_schema_unrecognized');continue
                for item in rows:
                    if not isinstance(item,dict) or any(type(item.get(n)) is not int for n in ('fromIndex','toIndex')) or not 0<=item['fromIndex']<=item['toIndex']<=length:
                        gap('article_link_schema_unrecognized');continue
                    text=item.get('text');valid=isinstance(text,str)
                    if field=='urls':valid=bool(_safe_link(text))
                    elif field=='mentions':valid=valid and bool(re.fullmatch(r'[A-Za-z0-9_]{1,15}',text))
                    else:valid=valid and 0<len(text)<=128 and all(c.isalnum() or c=='_' for c in text)
                    if not valid:gap('article_link_unrecognized');continue
                    safe_rows.append({k:item[k] for k in ('text','fromIndex','toIndex')})
                clean_data[field]=safe_rows
            block['data']=clean_data
        if not any(b['text'].strip() or b['entityRanges'] for b in content['blocks']):gap('article_body_empty')
    cover=result.get('cover_media');has_cover=cover is not None
    if has_cover:
        info=cover.get('media_info') if isinstance(cover,dict) else None
        url,mime=source_image(info.get('original_img_url') if isinstance(info,dict) else None)
        assets.append(dict(asset_id='article_cover',candidate_id='article_cover',position=0,kind='image',role='cover',url=url,mime=mime))
    gaps.extend(local)
    return dict(article_id=article_id or None,carrier_status_id=status_id,title=title,content=content,
        media_entities=projected,media_map=media_map,has_cover=has_cover,complete=content is not None and not local)

def _fx_author(post,source_id):
    from .providers.x import _source_id
    ids=[post[k] for k in ('id_str','id') if k in post]
    if not ids or any(type(value) not in (str,int) or str(value)!=source_id for value in ids):
        raise ValueError('x_identity_mismatch')
    user=post.get('author')
    if (not isinstance(user,dict) or not isinstance(user.get('screen_name'),str)
        or not re.fullmatch(r'[A-Za-z0-9_]{1,15}',user['screen_name'])
        or user.get('protected',False) is not False or post.get('__typename') not in (None,'Tweet')
        or any(k in post for k in ('error','errors'))):
        raise ValueError('x_source_unavailable')
    author=user['screen_name']
    try:
        permalink=safe_url(post['url'])
        if (_source_id(post['url'])!=source_id or permalink.scheme!='https' or permalink.query
            or permalink.fragment or permalink.path!='/'+author+'/status/'+source_id
            or post.get('provider','twitter')!='twitter'):raise ValueError('x_identity_mismatch')
    except (KeyError,TypeError,AttributeError):raise ValueError('x_identity_mismatch') from None
    return author

def _post_text(post,*,fx=False):
    text=post.get('full_text') if isinstance(post.get('full_text'),str) else post.get('text')
    gaps=[];complete_note=False
    if fx:
        if post.get('is_note_tweet') is True:
            note=post.get('raw_text')
            if not isinstance(note,dict) or not isinstance(note.get('text'),str) or not note['text'].strip():
                gaps.append('long_text_source_missing')
            else:
                text=note['text']
                if note.get('isTruncated',False) is not False:gaps.append('long_text_truncated')
                else:complete_note=True
        elif post.get('is_note_tweet') is not False:gaps.append('long_text_completeness_unverified')
    if 'note_tweet' in post:
        note=post['note_tweet']
        result=note.get('note_tweet_results',{}).get('result') if isinstance(note,dict) and isinstance(note.get('note_tweet_results'),dict) else None
        if isinstance(result,dict) and isinstance(result.get('text'),str) and result['text'].strip():
            text=result['text']
            if result.get('isTruncated',False) is not False:gaps.append('long_text_truncated')
            else:complete_note=True
        else:gaps.append('long_text_source_missing')
    return text,gaps,complete_note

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
        source_kind='oembed';gaps.extend(('embed_media_unverified','source_text_completeness_unverified'))
    else:
        fx=isinstance(data,dict) and 'tweet' in data
        if fx and (type(data.get('code')) is not int or data['code']!=200 or any(k in data for k in ('error','errors'))):
            raise ValueError('x_source_unavailable')
        post=data.get('tweet') if isinstance(data,dict) and 'tweet' in data else data
        if not isinstance(post,dict) or str(post.get('id_str') or post.get('id'))!=source_id or any(k in post for k in ('error','errors')):raise ValueError('x_identity_mismatch')
        if post.get('__typename') not in (None,'Tweet'):raise ValueError('x_source_unavailable')
        user=post.get('user') or post.get('author')
        if not isinstance(user,dict) or not isinstance(user.get('screen_name'),str) or not re.fullmatch(r'[A-Za-z0-9_]{1,15}',user['screen_name']) or user.get('protected',False) is not False:raise ValueError('x_source_unavailable')
        author=_fx_author(post,source_id) if fx else user['screen_name']
        text,text_gaps,_=_post_text(post,fx=fx);gaps.extend(text_gaps)
        if not isinstance(text,str):raise ValueError('x_text_schema_unrecognized')
        body='<p>'+escape(text).replace('\n','<br>')+'</p>'
        source_kind='fxembed' if fx else 'structured'
        # Fx's documented empty media object means no media. Missing fields and
        # malformed non-empty shapes remain unknown; no raw bytes are rewritten.
        projection=post
        if fx and post.get('media')=={} and 'mediaDetails' not in post:projection={**post,'mediaDetails':[]}
        assets,image_gaps=_images(projection);gaps.extend(image_gaps)
        if 'article' in post:article=_article(post['article'],source_id,assets,gaps)
        quoted=post.get('quoted_tweet') or post.get('quote')
        quote_id=post.get('quoted_tweet_id_str')
        if isinstance(quoted,dict):
            nested_quote_id=str(quoted.get('id_str') or quoted.get('id') or '')
            # The parent's reference is authoritative; a nested snapshot cannot
            # replace it or prove its body without a matching identity.
            quote_id=quote_id or nested_quote_id
            full,quote_gaps,complete_note=_post_text(quoted,fx=fx)
            if nested_quote_id!=quote_id:quote_gaps.append('identity_unverified')
            if fx:
                try:_fx_author(quoted,quote_id)
                except ValueError:quote_gaps.append('identity_unverified')
            if quote_gaps:
                full=None;gaps.extend('quote_'+reason for reason in quote_gaps)
            if quoted.get('isTruncated') is True and not complete_note:full=None;gaps.append('quote_body_truncated')
            if _ID.fullmatch(quote_id) and isinstance(full,str) and full.strip() and quoted.get('__typename') not in ('TweetTombstone',):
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
    ids=[a['asset_id'] for a in assets]
    if any(not isinstance(value,str) or not _ASSET_ID.fullmatch(value) for value in ids):raise ValueError('article_asset_id_invalid')
    photo_map={value:value for value in ids}
    payload=json.dumps(dict(content=article['content'],media_entities=article['media_entities'],photo_map=photo_map,
        media_map=article.get('media_map',{}),allowed_asset_ids=ids)).encode()
    if len(payload)>MAX_INPUT:raise ValueError('article_input_limit')
    try:
        result=subprocess.run([executable,'--max-old-space-size=64',str(Path(__file__).parent/'vendor/x/driver.mjs')],input=payload,
            stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout,check=False)
        if result.returncode or len(result.stdout)>MAX_OUTPUT:raise ValueError('article_renderer_failed')
        output=json.loads(result.stdout)
        if output.get('wasTruncated') is not False or not isinstance(output.get('html'),str):raise ValueError('article_renderer_truncated')
        return output['html']
    except (OSError,subprocess.TimeoutExpired,UnicodeError,json.JSONDecodeError) as exc:raise ValueError('article_renderer_failed') from exc

def _body(parsed,*,deadline=None,node_binary=None):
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
        body+=render_article(parsed['article'],parsed['assets'],deadline=deadline,node_binary=node_binary) if parsed['article']['content'] else '<p>[Article body not acquired]</p>'
        if not parsed['article'].get('complete'):body+='<p>[Article content incomplete]</p>'
    # Post photos are not inserted by the article renderer; preserve their order.
    for a in parsed['assets']:
        if not a['asset_id'].startswith(('article_','quote_')):body+=('<img src="'+a['asset_id']+'" alt="'+a['asset_id']+'">') if a['kind']=='image' else '<p>[Video requires media backend]</p>'
    body+='<p>Scope: single post; quoted content only when included in the source snapshot.</p>'
    parser=dom.HTMLParser(no_network=True,remove_comments=True)
    tree=dom.fragment_fromstring(body,create_parent='div',parser=parser)
    if any(e.level_name=='FATAL' or e.type_name=='ERR_RESOURCE_LIMIT' for e in parser.error_log):raise ValueError('x_render_parser_limit')
    allowed={a['asset_id'] for a in parsed['assets']};unknown=[]
    for index,node in enumerate(tree.xpath('.//img|.//video|.//source'),1):
        # A source-less video is a container, not another media reference.
        # Its sources still pass through this loop individually, including
        # unknown children; offline rendering uses the adopted asset map.
        if node.tag=='video' and not node.get('src') and node.find('source') is not None:continue
        if node.get('src') in allowed:continue
        missing_id=f'unresolved_media_{index:03d}';unknown.append(missing_id)
        replacement=dom.Element('span');replacement.text='[Unresolved media reference]';replacement.tail=node.tail
        if node.getparent() is not None:node.getparent().replace(node,replacement)
    _clean_body(tree)
    return tree,unknown

def to_markdown(parsed,*,deadline=None,node_binary=None):
    converter=HTML2Text();converter.body_width=0;converter.unicode_snob=True
    tree,_=_body(parsed,deadline=deadline,node_binary=node_binary)
    md=converter.handle(dom.tostring(tree,encoding='unicode'))
    return re.sub(r'<(?=[/!?A-Za-z])','&lt;',md)

def original_completeness(raw,source_id):
    p=parse_original(raw,source_id);assets=p['assets'];gaps=list(p['missing_reasons'])
    if assets:gaps.append('media_adoption_pending')
    if any(not a['url'] or not a['mime'] for a in assets):gaps.append('media_source_unresolved')
    if len(assets)>63:gaps.append('candidate_contract_limit')
    text_gaps=[s for s in gaps if s.startswith(('article_','quote_','long_text_','source_text_'))]
    unknown_media=p['source_kind']=='oembed' or any('schema' in s for s in gaps)
    observed=1+int(bool(p['quote']))+int(bool(p['article'] and p['article'].get('complete')))
    return dict(requested_scope='single_public_embed_snapshot' if p['source_kind']=='oembed' else 'single_public_post_snapshot',
        required=['text']+(['media'] if assets or unknown_media else []),
        text=dict(status='partial' if text_gaps else 'complete',expected=None if text_gaps else observed,observed=observed),
        media=dict(status='partial' if assets or unknown_media else 'unknown',expected=None if unknown_media else len(assets) or None,observed=None),
        attachments=dict(status='unknown',expected=None,observed=None),source_snapshot_sha256=p['source_snapshot_sha256'],missing_reasons=list(dict.fromkeys(gaps)))

def render_offline(parsed,asset_paths,*,deadline=None,node_binary=None):
    validate_asset_paths(asset_paths);tree,unknown=_body(parsed,deadline=deadline,node_binary=node_binary);missing=list(unknown);represented=set()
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
