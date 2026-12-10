"""Readable Reddit Listing snapshots; clean-room first-party gallery & comment parser.

No PRAW, OAuth, account configuration, morechildren expansion or network client.
Comments retain exactly the loaded tree/ranges and never become full by deletion
of more placeholders. Original wire bytes remain separate from these derivations.
"""
from html import escape
import hashlib
import json
from pathlib import Path
import re
import time
from .wechat_content import validate_asset_paths

MAX_INPUT=2*1024*1024
_ID=re.compile(r'[a-z0-9]{1,32}\Z')

def _unique(pairs):
    obj={}
    for key,value in pairs:
        if key in obj:raise ValueError('reddit_duplicate_field')
        obj[key]=value
    return obj

def _gallery_urls(source,*,deadline=None):
    payload=json.dumps(source).encode()
    if len(payload)>MAX_INPUT:raise ValueError('gallery_input_limit')
    if deadline is not None and deadline-time.monotonic()<=0:raise ValueError('gallery_deadline')
    gallery=source.get('gallery_data') if isinstance(source,dict) else None
    meta=source.get('media_metadata') if isinstance(source,dict) else None
    if not isinstance(gallery,dict) or not isinstance(meta,dict):
        return []
    urls=[]
    for item in gallery.get('items') or ():
        if not isinstance(item,dict):
            continue
        mid=item.get('media_id')
        data=meta.get(mid)
        if not isinstance(data,dict) or data.get('status')!='valid':
            continue
        src=data.get('s')
        if not isinstance(src,dict):
            continue
        url=src.get('u') or src.get('gif') or src.get('mp4')
        if isinstance(url,str) and url:
            urls.append(url.partition('?')[0].replace('/preview.','/i.',1))
    return urls

def _assets(post,*,deadline=None):
    from .providers.reddit import _image_mime,_media_url
    from datetime import datetime,timezone
    assets=[];gaps=[];unknown=False
    if post.get('is_gallery') is True:
        gallery=post.get('gallery_data');metadata=post.get('media_metadata')
        if not isinstance(gallery,dict) or not isinstance(gallery.get('items'),list) or not isinstance(metadata,dict):
            return [],['gallery_schema_unrecognized'],True
        items=gallery['items'];valid=[];valid_metadata={}
        for index,item in enumerate(items,1):
            media_id=item.get('media_id') if isinstance(item,dict) else None
            valid_id=isinstance(media_id,str) and bool(re.fullmatch(r'[A-Za-z0-9_-]{1,96}',media_id))
            asset_id='gallery_'+media_id if valid_id else f'gallery_position_{index:03d}'
            row=metadata.get(media_id) if valid_id else None
            src=row.get('s') if isinstance(row,dict) else None
            raw=(src.get('u') or src.get('gif') or src.get('mp4')) if isinstance(src,dict) else None
            okay=isinstance(row,dict) and row.get('status')=='valid' and isinstance(raw,str)
            assets.append(dict(asset_id=asset_id,candidate_id=asset_id,position=index,kind='image',role='content',url=None,mime=None))
            if okay:valid.append((item,assets[-1]));valid_metadata[media_id]=row
            else:gaps.append('media_source_unresolved')
        if valid:
            try:urls=_gallery_urls({'gallery_data':{'items':[i for i,a in valid]},'media_metadata':valid_metadata,'id':post['id']},deadline=deadline)
            except ValueError:urls=[];gaps.append('gallery_selection_failed')
            if len(urls)!=len(valid):gaps.append('gallery_selection_incomplete')
            for (_,asset),url in zip(valid,urls):
                checked=_media_url(url,datetime.now(timezone.utc))
                if checked is None:gaps.append('media_source_unresolved');continue
                asset['url']=checked[0];asset['mime']='video/mp4' if url.split('?',1)[0].lower().endswith('.mp4') else _image_mime(url)
                if asset['mime']=='video/mp4':asset['kind']='video'
                if asset['mime'] is None:gaps.append('media_source_unresolved')
    else:
        raw=post.get('url_overridden_by_dest') or post.get('url')
        mime=_image_mime(raw) if isinstance(raw,str) else None
        if mime:
            checked=_media_url(raw,datetime.now(timezone.utc))
            assets.append(dict(asset_id='post_image',candidate_id='post_image',position=1,kind='image',role='content',url=checked[0] if checked else None,mime=mime))
        if post.get('is_gallery') not in (None,False):gaps.append('gallery_schema_unrecognized');unknown=True
        if post.get('is_video') is True:
            assets.append(dict(asset_id='video_original',candidate_id='video_original',position=1,kind='video',role='content',url=None,mime='video/mp4'));gaps.append('video_backend_required')
        elif post.get('is_self') is not True and not assets:
            # A link/unknown post is not proof of no media or attached content.
            gaps.append('linked_content_unverified');unknown=True
        selftext=post.get('selftext')
        if isinstance(selftext,str) and re.search(r'!\[[^\]]*\]\s*\(',selftext) or post.get('media_metadata') not in (None,{}):
            gaps.append('inline_media_unverified');unknown=True
    return assets,list(dict.fromkeys(gaps)),unknown

def _comments(payload,scope,post):
    from .providers.reddit import _children
    if scope=='none':return [],[],[],False,[]
    if len(payload)<2:return [],[],[],False,['comments_snapshot_missing']
    pending=list(reversed(_children(payload[1])));comments=[];ids=[];more=[];gaps=[];seen=set();visited=0
    while pending:
        row=pending.pop();visited+=1
        if visited>10000:gaps.append('comment_snapshot_limit');break
        if not isinstance(row,dict) or not isinstance(row.get('data'),dict):gaps.append('comment_schema_unrecognized');continue
        data=row['data']
        if row.get('kind')=='more':
            children=data.get('children');count=data.get('count')
            if not isinstance(children,list) or any(not isinstance(x,str) or not _ID.fullmatch(x) for x in children):
                children=None;gaps.append('comment_schema_unrecognized')
            more.append(dict(id=data.get('id'),parent_id=data.get('parent_id'),children=children,
                             count=count if type(count) is int and count>=0 else None))
            gaps.append('comments_more_unexpanded');continue
        if row.get('kind')!='t1':gaps.append('comment_schema_unrecognized');continue
        identifier=data.get('id');body=data.get('body')
        if not isinstance(identifier,str) or not _ID.fullmatch(identifier) or identifier in seen or data.get('link_id')!='t3_'+post['id']:
            gaps.append('comment_identity_unrecognized');continue
        seen.add(identifier);ids.append(identifier)
        if not isinstance(body,str):body='[Comment body unavailable]';gaps.append('comment_body_unavailable')
        comments.append(dict(id=identifier,parent_id=data.get('parent_id'),author=data.get('author'),body=body))
        replies=data.get('replies')
        if isinstance(replies,dict):
            try:pending.extend(reversed(_children(replies)))
            except ValueError:gaps.append('comment_schema_unrecognized')
        elif replies not in ('',None):gaps.append('comment_schema_unrecognized')
    total=post.get('num_comments')
    complete=not gaps and type(total) is int and total==len(ids)
    if not complete and not more and not gaps:gaps.append('comments_total_unverified')
    return comments,ids,more,complete,list(dict.fromkeys(gaps))

def parse_original(raw,source_id,*,comment_scope='loaded_snapshot',deadline=None):
    from .providers.reddit import _json_post,_Target,ID
    if type(raw) is not bytes or not 0<len(raw)<=MAX_INPUT:raise ValueError('reddit_snapshot_limit')
    if comment_scope not in ('none','loaded_snapshot'):raise ValueError('comment_scope_invalid')
    if not isinstance(source_id,str) or not re.fullmatch(r't[13]_[a-z0-9]{1,32}',source_id):raise ValueError('reddit_identity_invalid')
    payload=json.loads(raw.decode('utf-8-sig'),object_pairs_hook=_unique,
        parse_constant=lambda _:(_ for _ in ()).throw(ValueError('reddit_snapshot_invalid')))
    if not isinstance(payload,list) or not payload or not isinstance(payload[0],dict):raise ValueError('reddit_listing_invalid')
    rows=payload[0].get('data',{}).get('children')
    if not isinstance(rows,list) or len(rows)!=1 or not isinstance(rows[0].get('data'),dict):raise ValueError('reddit_post_invalid')
    initial=rows[0]['data'];post_id=initial.get('id')
    if not isinstance(post_id,str) or not ID.fullmatch(post_id):raise ValueError('reddit_post_identity_invalid')
    comment_id=source_id[3:] if source_id.startswith('t1_') else None
    if comment_id is None and post_id!=source_id[3:]:raise ValueError('reddit_identity_mismatch')
    post,selected,canonical,access=_json_post(payload,_Target(post_id,comment_id,initial.get('subreddit')))
    body=selected.get('body') if comment_id else post.get('selftext')
    gaps=[]
    if not isinstance(body,str):body='[Post body unavailable]';gaps.append('body_schema_unrecognized')
    assets,media_gaps,unknown=_assets(post,deadline=deadline) if not comment_id else ([],[],False)
    comments,ids,more,complete,comment_gaps=_comments(payload,comment_scope,post) if not comment_id else ([],[],[],False,[])
    gaps+=media_gaps+comment_gaps
    return dict(source='reddit',source_id=source_id,post_id=post_id,comment_id=comment_id,title=post.get('title') or 'Reddit',
        author=selected.get('author'),canonical_url=canonical,access=access,body=body,assets=assets,
        comment_scope='focal_comment' if comment_id else comment_scope,comments=comments,observed_comment_ids=ids,
        more_ranges=more,comments_complete=complete,media_expected_unknown=unknown,missing_reasons=list(dict.fromkeys(gaps)),
        crosspost_parent=post.get('crosspost_parent'),source_snapshot_sha256=hashlib.sha256(raw).hexdigest())

def to_markdown(parsed):
    sections=['# '+str(parsed['title']),parsed['body']]
    if parsed['crosspost_parent']:sections.append('Crosspost source: '+str(parsed['crosspost_parent']))
    for a in parsed['assets']:sections.append(('![Image %d](%s)' if a['kind']=='image' else '[Video %d](%s)')%(a['position'],a['asset_id']))
    if parsed['comment_scope']=='loaded_snapshot':
        sections.append('## Comments — loaded snapshot')
        for comment in parsed['comments']:sections.append('### '+comment['id']+'\n\n'+comment['body'])
        sections.append('Comments complete: '+str(parsed['comments_complete']).lower())
        if parsed['more_ranges']:sections.append('Unexpanded comment ranges: '+str(len(parsed['more_ranges'])))
    elif parsed['comment_scope']=='none':sections.append('Scope: post body only; comments not archived.')
    return re.sub(r'<(?=[/!?A-Za-z])','&lt;','\n\n'.join(sections))+'\n'

def original_completeness(raw,source_id,*,comment_scope='loaded_snapshot',deadline=None):
    p=parse_original(raw,source_id,comment_scope=comment_scope,deadline=deadline);assets=p['assets'];gaps=list(p['missing_reasons'])
    if assets:gaps.append('media_adoption_pending')
    if any(not a['url'] or not a['mime'] for a in assets):gaps.append('media_source_unresolved')
    if len(assets)>63:gaps.append('candidate_contract_limit')
    text_partial=any(s.startswith(('body_','comment')) for s in gaps)
    observed=1+len(p['observed_comment_ids'])
    return dict(requested_scope='reddit_post_body_only' if p['comment_scope']=='none' else 'reddit_focal_comment' if p['comment_id'] else 'reddit_post_with_loaded_comments',
        required=['text']+(['media'] if assets or p['media_expected_unknown'] else []),
        text=dict(status='partial' if text_partial else 'complete',expected=None if text_partial else observed,observed=observed),
        media=dict(status='partial' if assets or p['media_expected_unknown'] else 'unknown',expected=None if p['media_expected_unknown'] else len({a['asset_id'] for a in assets}) or None,observed=None),
        attachments=dict(status='unknown',expected=None,observed=None),source_snapshot_sha256=p['source_snapshot_sha256'],missing_reasons=list(dict.fromkeys(gaps)))

def render_offline(parsed,asset_paths):
    validate_asset_paths(asset_paths);missing=[];parts=['<h1>'+escape(str(parsed['title']))+'</h1><pre>'+escape(parsed['body'])+'</pre>']
    for a in parsed['assets']:
        path=asset_paths.get(a['asset_id'])
        if not path:missing.append(a['asset_id']);parts.append('<p>[missing '+escape(a['asset_id'])+']</p>')
        elif a['kind']=='image':parts.append('<img src="'+escape(path,quote=True)+'" alt="'+escape(a['asset_id'])+'">')
        else:parts.append('<video controls src="'+escape(path,quote=True)+'"></video>')
    for comment in parsed['comments']:parts.append('<h2>'+escape(comment['id'])+'</h2><pre>'+escape(comment['body'])+'</pre>')
    parts.append('<p>Comment scope: '+escape(parsed['comment_scope'])+'; comments complete: '+str(parsed['comments_complete']).lower()+'</p>')
    if parsed['more_ranges']:parts.append('<p>Unexpanded comment ranges: '+str(len(parsed['more_ranges']))+'</p>')
    csp="default-src 'none'; img-src 'self'; media-src 'self'; base-uri 'none'; form-action 'none'"
    return dict(html='<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="'+escape(csp,quote=True)+'"></head><body>'+''.join(parts)+'</body></html>',missing_asset_ids=missing)
