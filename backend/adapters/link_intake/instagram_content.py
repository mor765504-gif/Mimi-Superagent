"""Pure, bounded single-post caption/ordered-media plan over native page nodes.

Fields grounded in Instaloader 4.14.2 Post.caption/get_sidecar_nodes and gallery-dl
1.32.16 InstagramExtractor._parse_post; no library session or lazy object is
created. Existing repository native page decoder is reused. Library fields are
not authorization defaults. Anonymous selected size is not an account original.
"""
import copy,hashlib,re,math
from pathlib import PurePosixPath
from .contracts import safe_url
from .errors import ProviderResolutionError

_MIMES={'.jpg':'image/jpeg','.jpeg':'image/jpeg','.png':'image/png','.webp':'image/webp',
        '.gif':'image/gif','.mp4':'video/mp4'}

def _positive(value):return value if type(value) is int and 0<value<=1000000 else None

def _best(rows,kind,asset_id,role,position):
    choices=[]
    for index,row in enumerate(rows if isinstance(rows,list) else []):
        if not isinstance(row,dict):continue
        raw=row.get('url')
        try:
            parsed=safe_url(raw,ephemeral=True)
            if parsed.scheme!='https' or parsed.port not in (None,443) or not any(
                    parsed.hostname.endswith('.'+domain) for domain in ('cdninstagram.com','fbcdn.net')):continue
        except (ValueError,TypeError):continue
        mime=_MIMES.get(PurePosixPath(parsed.path).suffix.lower())
        if mime is None or not mime.startswith(kind+'/'):continue
        width,height=_positive(row.get('width')),_positive(row.get('height'))
        rank=(width is not None and height is not None,(width or 0)*(height or 0),-index)
        choices.append((rank,dict(asset_id=asset_id,candidate_id=asset_id,role=role,position=position,
            kind=kind,mime=mime,url=raw,width=width,height=height,priority=100)))
    return max(choices,key=lambda row:row[0])[1] if choices else None

def _caption(media,schema):
    if schema=='modern':
        if 'caption' not in media:return None,'unknown'
        if media['caption'] is None:return None,'absent'
        value=media['caption'].get('text') if isinstance(media['caption'],dict) else None
    else:
        if 'edge_media_to_caption' not in media:return None,'unknown'
        edges=media['edge_media_to_caption'].get('edges') if isinstance(media['edge_media_to_caption'],dict) else None
        if edges==[]:return None,'absent'
        value=edges[0].get('node',{}).get('text') if isinstance(edges,list) and edges and isinstance(edges[0],dict) else None
    if type(value) is not str or len(value.encode('utf-8'))>256*1024:return None,'unknown'
    if any(ord(char)<32 and char not in '\n\r\t' for char in value):return None,'unknown'
    return (value,'available') if value else (None,'absent')

def plan_native(schema,media,expected_shortcode,*,snapshot_sha256=None):
    if type(expected_shortcode) is not str or re.fullmatch(r'[A-Za-z0-9_-]{1,64}',expected_shortcode) is None:
        raise ValueError('instagram_identity_invalid')
    if schema not in ('modern','legacy') or not isinstance(media,dict):raise ValueError('instagram_schema_unknown')
    if media.get('code' if schema=='modern' else 'shortcode')!=expected_shortcode:raise ValueError('source_id_mismatch')
    owner=media.get('user' if schema=='modern' else 'owner')
    if not isinstance(owner,dict) or owner.get('is_private') is not False:
        raise ProviderResolutionError('private' if isinstance(owner,dict) and owner.get('is_private') is True else 'unavailable')
    caption,caption_status=_caption(media,schema)
    nodes=(media.get('carousel_media') if media.get('media_type')==8 else [media]) if schema=='modern' else (
        [edge.get('node') if isinstance(edge,dict) else None for edge in media.get('edge_sidecar_to_children',{}).get('edges',[])]
        if media.get('__typename')=='GraphSidecar' and isinstance(media.get('edge_sidecar_to_children'),dict) else [media])
    if not isinstance(nodes,list) or not nodes or len(nodes)>64:raise ValueError('carousel_schema_unknown')
    assets=[];unknown=[];gaps=[]
    for position,node in enumerate(nodes,1):
        asset_id=f'item-{position:02d}'
        if isinstance(node,dict):
            child_owner=node.get('user' if schema=='modern' else 'owner')
            if isinstance(child_owner,dict) and child_owner.get('is_private') is not None and child_owner.get('is_private') is not False:raise ProviderResolutionError('unavailable')
        media_type=node.get('media_type') if isinstance(node,dict) and type(node.get('media_type')) is int else None
        typename=node.get('__typename') if isinstance(node,dict) else None
        kind=('image' if media_type==1 else 'video' if media_type==2 else None) if schema=='modern' else (
            'image' if typename=='GraphImage' else 'video' if typename=='GraphVideo' else None)
        if kind is None:
            unknown.append(dict(position=position,raw=copy.deepcopy(node)));gaps.append('media_node_unknown');continue
        if schema=='modern':
            images=node.get('image_versions2',{});images=images.get('candidates') if isinstance(images,dict) else None
            rows=node.get('video_versions') if kind=='video' else images
        else:
            dimensions=node.get('dimensions');dimensions=dimensions if isinstance(dimensions,dict) else {}
            rows=[dict(url=node.get('video_url' if kind=='video' else 'display_url'),**dimensions)]
            images=[dict(url=node.get('display_url'),**dimensions)]
        chosen=_best(rows,kind,asset_id,'content',position)
        if chosen:
            if kind=='video':
                audio=node.get('has_audio');duration=node.get('video_duration')
                chosen.update(audio_expected=audio if type(audio) is bool else None,
                    duration=duration if type(duration) in (int,float) and math.isfinite(duration) and duration>0 else None)
            assets.append(chosen)
        else:
            gaps.append('original_media_unavailable')
            if isinstance(rows,list) and any(isinstance(row,dict) and type(row.get('url')) is str and
                   PurePosixPath(row['url'].split('?',1)[0]).suffix.lower() not in _MIMES for row in rows):
                gaps.append('unsupported_original_mime')
        if kind=='video':
            cover=_best(images,'image',asset_id+'-preview','cover',position)
            if cover:assets.append(cover)
        if isinstance(node,dict) and node.get('video_dash_manifest') and chosen is None:gaps.append('dash_media_unresolved')
    if caption_status=='unknown':gaps.append('caption_unknown')
    return dict(schema='instagram-content-private-v1',source='instagram',source_id=expected_shortcode,
        source_snapshot_sha256=snapshot_sha256,caption=caption,caption_status=caption_status,
        author=owner.get('username') if type(owner.get('username')) is str else None,
        published_at=media.get('taken_at' if schema=='modern' else 'taken_at_timestamp'),
        expected_media=len(nodes),assets=assets,unknown_nodes=unknown,image_quality='best_available_anonymous',
        missing_reasons=list(dict.fromkeys(gaps)))

def parse_original(raw,expected_shortcode):
    from .providers.instagram import _payload
    if type(raw) is not bytes or not 0<len(raw)<=2*1024*1024:raise ValueError('instagram_page_invalid')
    try:schema,media=_payload(raw.decode('utf-8-sig'))
    except UnicodeError:raise ValueError('instagram_page_invalid') from None
    return plan_native(schema,media,expected_shortcode,snapshot_sha256=hashlib.sha256(raw).hexdigest())

def original_completeness(raw,source_id):
    plan=parse_original(raw,source_id);caption=plan['caption_status'];count=plan['expected_media']
    return dict(requested_scope='single_instagram_post',required=['text','media'],
        text=dict(status='unknown' if caption=='unknown' else 'complete',
            expected=None if caption=='unknown' else int(caption=='available'),
            observed=None if caption=='unknown' else int(caption=='available')),
        media=dict(status='partial',expected=count,observed=None),
        attachments=dict(status='unknown',expected=None,observed=None),
        source_snapshot_sha256=plan['source_snapshot_sha256'],
        missing_reasons=plan['missing_reasons']+(['media_adoption_pending'] if count else []))

def derive_caption(raw,source_id):
    plan=parse_original(raw,source_id)
    if plan['caption_status']=='unknown':raise ValueError('caption_unknown')
    return dict(text=plan['caption'] or '',format='plain',content_kind='caption',derived=True,
        source_snapshot_sha256=plan['source_snapshot_sha256'],source_id=source_id)

def describe(info,requested_url):
    """Pre-clean callback; optional captured native nodes are host-private.

    Plain yt-dlp entries may have filtered photos. They are never a full carousel
    catalog and are not traversed. No general playlist acceptance is changed.
    """
    from .providers.instagram import InstagramProvider
    from .youtube_auxiliary import selected_audio
    _,shortcode=InstagramProvider.canonicalize(requested_url)
    if not isinstance(info,dict) or info.get('extractor_key')!='Instagram' or info.get('id')!=shortcode:
        raise ValueError('instagram_source_identity_mismatch')
    if info.get('availability') in ('private','unlisted','premium_only','subscriber_only','needs_auth'):
        raise ValueError('instagram_access_unavailable')
    if '_native_media' in info:
        plan=plan_native(info.get('_native_schema'),info['_native_media'],shortcode,
            snapshot_sha256=info.get('_source_snapshot_sha256'))
        plan['selected_audio']=selected_audio(info)
        return plan
    if info.get('_type','video') not in ('video','playlist'):raise ValueError('instagram_schema_unknown')
    value=info.get('description');caption,status=_caption({'caption':{'text':value}},'modern') if 'description' in info else (None,'unknown')
    return dict(schema='instagram-content-private-v1',source='instagram',source_id=shortcode,
        source_snapshot_sha256=None,caption=caption,caption_status=status,assets=[],unknown_nodes=[],
        expected_media=None,selected_audio=selected_audio(info),image_quality='unknown',
        missing_reasons=['carousel_native_catalog_required'] if info.get('_type')=='playlist' else ['native_media_catalog_required'])
