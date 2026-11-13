"""Traceable Python port of fixed BBDownNext pure opus parsing/rendering.

BBDownNext 581cc986e0385da190eb6bf2a322af2e7611b485, MIT; original C# sources
and LICENSE/NOTICE live in vendor/bilibili_opus. No .NET/service/client is run.
Differences: bound/confirm source identity; preserve unknown raw nodes and mark
partial; never silently omit unknown rich structure; renderer uses local assets.
"""
import copy,hashlib,html,json,re
from html.parser import HTMLParser
from pathlib import PurePosixPath
from .contracts import safe_url

MAX_PAGE=2*1024*1024

def _object(pairs):
    result={}
    for key,value in pairs:
        if key in result:raise ValueError('duplicate_json_key')
        result[key]=value
    return result
_DECODER=json.JSONDecoder(object_pairs_hook=_object,parse_constant=lambda _:(_ for _ in ()).throw(ValueError('invalid_json')))

def _text(value):return value if type(value) is str else ''
def _mapping(value):return value if isinstance(value,dict) else {}

def _link(value):
    if type(value) is not str or not value:return None
    if value.startswith('//'):value='https:'+value
    try:
        parsed=safe_url(value,ephemeral=True)
        return value if parsed.scheme in ('https','http') else None
    except (ValueError,TypeError):return None

def _escape(value):return re.sub(r'([\\`*_\[\]<>])',r'\\\1',value)
def _fence(value):return '`'*max(3,max([len(m[0])+1 for m in re.finditer(r'`+',value)]+[3]))

def _safe_raw(value):
    if isinstance(value,dict):return {k:('[private source field]' if re.search(r'cookie|authorization|token|signature|session',k,re.I) else _safe_raw(v)) for k,v in value.items()}
    if isinstance(value,list):return [_safe_raw(v) for v in value]
    if isinstance(value,str):return re.sub(r'https?://[^\s"<>]+','[source locator retained in snapshot]',value)
    return value

class _PageScripts(HTMLParser):
    def __init__(self):super().__init__(convert_charrefs=False);self.inside=False;self.parts=[];self.scripts=[]
    def handle_starttag(self,tag,attrs):
        if tag=='script':self.inside=True;self.parts=[]
    def handle_data(self,data):
        if self.inside:self.parts.append(data)
    def handle_endtag(self,tag):
        if tag=='script' and self.inside:self.scripts.append(''.join(self.parts));self.inside=False


def _payload(raw):
    try:text=raw.decode('utf-8-sig')
    except UnicodeError:raise ValueError('opus_source_invalid') from None
    if text.lstrip().startswith('{'):
        return _DECODER.decode(text)
    parser=_PageScripts();parser.feed(text);values=[]
    for script in parser.scripts:
        for match in re.finditer(r'\bwindow\.__INITIAL_STATE__\s*=\s*',script):
            suffix=script[match.end():].lstrip();value,end=_DECODER.raw_decode(suffix)
            if suffix[end:].strip() not in ('',';'):raise ValueError('opus_source_invalid')
            values.append(value)
    if len(values)!=1:raise ValueError('opus_schema_unknown')
    return values[0]


def parse_original(raw,source_id):
    if type(raw) is not bytes or not 0<len(raw)<=MAX_PAGE:raise ValueError('opus_source_invalid')
    if type(source_id) is not str or re.fullmatch(r'(?:cv)?[1-9][0-9]{0,31}',source_id) is None:raise ValueError('opus_identity_invalid')
    try:payload=_payload(raw)
    except (RecursionError,UnicodeError):raise ValueError('opus_source_invalid') from None
    stack=[(payload,0)];count=0
    while stack:
        value,depth=stack.pop();count+=1
        if depth>64 or count>20000:raise ValueError('opus_source_limit')
        if isinstance(value,dict):stack.extend((v,depth+1) for v in value.values())
        elif isinstance(value,list):stack.extend((v,depth+1) for v in value)
    if not isinstance(payload,dict):raise ValueError('opus_schema_unknown')
    is_cv=source_id.startswith('cv');expected=source_id[2:] if is_cv else source_id
    if 'code' in payload:
        if type(payload['code']) is not int or payload['code']!=0:raise ValueError('opus_unavailable')
        data=_mapping(payload.get('data'))
    else:data=payload
    unknown=[];gaps=[];assets=[];blocks=[]
    def missing(raw_node,reason):
        unknown.append(dict(index=len(unknown)+1,raw=copy.deepcopy(raw_node)));gaps.append(reason)
    def nodes(value):
        result=[]
        if not isinstance(value,list):missing(value,'rich_nodes_unknown');return result
        for node in value:
            if not isinstance(node,dict):missing(node,'rich_node_unknown');continue
            rich=_mapping(node.get('rich'));word=_mapping(node.get('word'));formula=_mapping(node.get('formula'))
            if rich:
                label=_text(rich.get('orig_text')) or _text(rich.get('text'));url=_link(rich.get('jump_url'))
                if rich.get('jump_url') and url is None:missing(node,'rich_link_unresolved')
                result.append(dict(text=label,url=url,bold=False,font=0))
            elif formula:
                if type(formula.get('latex_content')) is not str:missing(node,'formula_unknown')
                result.append(dict(text=_text(formula.get('latex_content')),url=None,bold=False,font=0,formula=True))
            elif word:
                style=_mapping(word.get('style'));font=word.get('font_size')
                result.append(dict(text=_text(word.get('words')),url=None,bold=style.get('bold') is True,font=font if type(font) is int else 0))
                if any(k not in ('bold',) and v not in (None,False,0,'') for k,v in style.items()):missing(node,'rich_style_unknown')
            else:missing(node,'rich_node_unknown')
        return result
    def images(rows,caption=''):
        ids=[]
        if not isinstance(rows,list):missing(rows,'image_nodes_unknown');return ids
        for pic in rows:
            if not isinstance(pic,dict):missing(pic,'image_node_unknown');continue
            asset_id=f'image-{len(assets)+1:02d}';url=_link(pic.get('url'))
            if url is None:gaps.append('image_source_unresolved')
            suffix=PurePosixPath(url.split('?',1)[0]).suffix.lower() if url else ''
            mime={'.jpg':'image/jpeg','.jpeg':'image/jpeg','.png':'image/png','.webp':'image/webp','.gif':'image/gif'}.get(suffix)
            if mime is None:gaps.append('image_mime_unknown')
            assets.append(dict(asset_id=asset_id,candidate_id=asset_id,role='content',priority=100,kind='image',
                url=url,mime=mime,caption=_text(pic.get('caption')) or caption,width=pic.get('width') if type(pic.get('width')) is int else None,
                height=pic.get('height') if type(pic.get('height')) is int else None))
            ids.append(asset_id)
            if pic.get('live_url'):missing(pic,'live_photo_unresolved')
        return ids
    def paragraph(para):
        if not isinstance(para,dict):missing(para,'paragraph_unknown');return dict(kind='unknown')
        pic=_mapping(para.get('pic'));code=_mapping(para.get('code'));listing=_mapping(para.get('list'))
        card=_mapping(para.get('link_card'));text=_mapping(para.get('text'));line=_mapping(para.get('line'))
        if isinstance(pic.get('pics'),list) and pic['pics']:
            caption=''.join(n['text'] for n in nodes(text['nodes'])) if text.get('nodes') else ''
            return dict(kind='image',assets=images(pic['pics'],caption))
        if code:return dict(kind='code',text=_text(code.get('content')),language=_text(code.get('lang')))
        if listing:
            items=[]
            if not isinstance(listing.get('items'),list):
                missing(para,'list_items_unknown');return dict(kind='unknown')
            if set(listing)-{'style','items'}:missing(listing,'list_fields_unknown')
            for item in listing['items']:
                if not isinstance(item,dict):missing(item,'list_item_unknown');continue
                items.append(dict(nodes=nodes(item.get('nodes')),level=item.get('level',1),order=item.get('order',1)))
            return dict(kind='list',ordered=listing.get('style')==1,items=items)
        if card:
            inner=_mapping(card.get('card'));label=_text(inner.get('title')) or _text(inner.get('show_text'))
            raw_url=inner.get('jump_url') or card.get('jump_url');url=_link(raw_url)
            if raw_url and url is None:missing(para,'rich_link_unresolved')
            return dict(kind='card',text=label,url=url)
        list_format=_mapping(_mapping(para.get('format')).get('list_format'))
        if list_format:return dict(kind='list',ordered=False,items=[dict(nodes=nodes(text.get('nodes')),level=list_format.get('level',1),order=list_format.get('order',1))])
        if para.get('para_type')==3:
            if isinstance(line.get('pic'),dict):return dict(kind='image',assets=images([line['pic']]))
            return dict(kind='divider')
        if isinstance(text.get('nodes'),list):
            inline=nodes(text['nodes']);font=max([n['font'] for n in inline]+[0]);bold=any(n['bold'] for n in inline)
            heading=2 if bold and font>=24 else 3 if bold and font>=22 else None
            return dict(kind='quote' if para.get('para_type')==4 else 'heading' if heading else 'text',nodes=inline,level=heading)
        missing(para,'paragraph_unknown');return dict(kind='unknown')
    title='';author=None;published=None;body_known=False
    if is_cv:
        native_id=data.get('id')
        if type(native_id) not in (int,str) or str(native_id)!=expected:raise ValueError('source_id_mismatch')
        title=_text(data.get('title'));author=_mapping(data.get('author')).get('name');published=data.get('publish_time')
        paras=_mapping(_mapping(data.get('opus')).get('content')).get('paragraphs')
        if isinstance(paras,list):blocks.extend(paragraph(p) for p in paras);body_known=True
        elif isinstance(data.get('content'),str):
            # Upstream's HTML/Quill fallback is best effort. Preserve raw rather
            # than call its silent plain-text reduction a complete document.
            missing(dict(content=data['content'],type=data.get('type')),'legacy_content_best_effort')
            blocks.append(dict(kind='legacy',text=data['content']));body_known=True
    else:
        item=_mapping(data.get('item'))
        if not item and isinstance(data.get('detail'),dict):
            native_id=data.get('opusId',data.get('id'));item=data['detail']
        else:native_id=item.get('id_str')
        if type(native_id) not in (int,str) or str(native_id)!=expected:raise ValueError('source_id_mismatch')
        basic=_mapping(item.get('basic'));title=_text(basic.get('title'))
        modules=item.get('modules')
        if not isinstance(modules,list):raise ValueError('opus_schema_unknown')
        for module in modules:
            if not isinstance(module,dict):missing(module,'module_unknown');continue
            if module.get('module_blocked') is not None or module.get('module_type')=='MODULE_TYPE_BLOCKED':raise ValueError('opus_access_unknown')
            top=_mapping(module.get('module_top'));album=_mapping(_mapping(top.get('display')).get('album'))
            if isinstance(album.get('pics'),list):blocks.append(dict(kind='image',assets=images(album['pics'])))
            content=_mapping(module.get('module_content'))
            if 'module_content' in module or module.get('module_type')=='MODULE_TYPE_CONTENT':
                if 'paragraphs' not in content or set(content)-{'paragraphs'}:
                    missing(module.get('module_content',module),'content_unknown')
            if 'paragraphs' in content:
                if isinstance(content['paragraphs'],list):blocks.extend(paragraph(p) for p in content['paragraphs']);body_known=True
                else:missing(content,'content_unknown')
            if isinstance(module.get('module_author'),dict):
                ma=module['module_author'];author=ma.get('name');published=ma.get('pub_ts')
            if isinstance(module.get('module_title'),dict):title=_text(module['module_title'].get('text')) or title
            if any(k.startswith('module_') and k not in ('module_type','module_top','module_content','module_author',
                    'module_title','module_topic','module_stat','module_interaction','module_bottom','module_tag') for k in module):missing(module,'module_unknown')
    if not body_known:gaps.append('content_unknown')
    return dict(schema='bilibili-opus-port-private-v1',source='bilibili',source_id=source_id,title=title,author=author,
        published_at=published,blocks=blocks,assets=assets,expected_media=len(assets),body_known=body_known,
        unknown_nodes=unknown,missing_reasons=list(dict.fromkeys(gaps)),source_snapshot_sha256=hashlib.sha256(raw).hexdigest())

def render_markdown(plan,asset_paths=None):
    asset_paths=asset_paths or {}
    for key,value in asset_paths.items():
        path=PurePosixPath(value) if type(value) is str else None
        if (path is None or not value or path.is_absolute() or '..' in path.parts or '\\' in value
                or any(c in value for c in ':<>?#[]()') or any(ord(c)<32 for c in value)):raise ValueError('asset_path_invalid')
    def inline(rows):
        values=[]
        for row in rows:
            # Formula source is displayed as inert literal LaTeX, not an
            # executable HTML/math fragment. No dollar/backtick delimiters.
            value=('<code class="source-latex">'+html.escape(row['text'],quote=False)
                .replace('$','&#36;').replace('`','&#96;').replace('\n','&#10;')+'</code>') if row.get('formula') else _escape(row['text'])
            if row.get('bold'):value='**'+value+'**'
            if row.get('url'):value='['+value+'](<'+row['url']+'>)'
            values.append(value)
        return ''.join(values)
    output=['# '+_escape(plan['title'])] if plan['title'] else []
    assets={a['asset_id']:a for a in plan['assets']}
    for block in plan['blocks']:
        kind=block['kind']
        if kind in ('text','heading','quote'):
            value=inline(block['nodes'])
            if kind=='heading':value='#'*block['level']+' '+value
            if kind=='quote':value='\n'.join('> '+line for line in value.split('\n'))
            output.append(value)
        elif kind=='image':
            for asset_id in block['assets']:
                target=asset_paths.get(asset_id);label=_escape(assets[asset_id]['caption'] or asset_id)
                output.append('!['+label+'](<'+target+'>)' if target else '['+label+': original image pending]')
        elif kind=='divider':output.append('---')
        elif kind=='code':
            decoded=html.unescape(block['text']);fence=_fence(decoded);language=re.sub(r'^language-','',block['language'])
            language=language if re.fullmatch(r'[A-Za-z0-9_+-]{0,32}',language) else ''
            output.append(fence+language+'\n'+decoded+'\n'+fence)
        elif kind=='list':
            lines=[]
            for item in block['items']:
                level=item['level'] if type(item['level']) is int and 1<=item['level']<=32 else 1
                order=item['order'] if type(item['order']) is int and item['order']>0 else 1
                lines.append('  '*level+(str(order)+'. ' if block['ordered'] else '- ')+inline(item['nodes']))
            output.append('\n'.join(lines))
        elif kind=='card':output.append('> '+('['+_escape(block['text'])+'](<'+block['url']+'>)' if block['url'] else _escape(block['text'])))
        elif kind=='legacy':
            fence=_fence(block['text']);output.append(fence+'html\n'+block['text']+'\n'+fence)
    if plan['unknown_nodes']:
        raw=json.dumps(_safe_raw(plan['unknown_nodes']),ensure_ascii=False,indent=2,allow_nan=False)
        fence=_fence(raw);output.append('Unsupported source structure (raw retained in original snapshot):\n'+fence+'json\n'+raw+'\n'+fence)
    return '\n\n'.join(output).rstrip()+'\n'

def original_completeness(raw,source_id):
    plan=parse_original(raw,source_id);unknown=bool(plan['unknown_nodes']);count=plan['expected_media']
    return dict(requested_scope='single_bilibili_opus_snapshot',required=['text']+(['media'] if count else []),
        text=dict(status='partial' if unknown else 'complete' if plan['body_known'] else 'unknown',
            expected=1 if plan['body_known'] else None,observed=1 if plan['body_known'] else None),
        media=dict(status='partial' if count else 'unknown',expected=count if count else None,observed=None),
        attachments=dict(status='unknown',expected=None,observed=None),source_snapshot_sha256=plan['source_snapshot_sha256'],
        missing_reasons=plan['missing_reasons']+(['media_adoption_pending'] if count else []))

# The thin leaf delegates every connection/DNS/redirect/deadline to the existing
# host fetcher. It is not the ported BBDownNext HTTP stack.
def select_url(url):
    try:
        parsed=safe_url(url)
        if parsed.scheme!='https' or parsed.port not in (None,443):return None
        if parsed.hostname in ('www.bilibili.com','bilibili.com'):
            match=re.fullmatch(r'/opus/([1-9][0-9]{0,31})/?',parsed.path)
            if match:return 'https://www.bilibili.com/opus/'+match[1],match[1]
            match=re.fullmatch(r'/read/(cv[1-9][0-9]{0,31})/?',parsed.path)
            if match:return 'https://www.bilibili.com/read/'+match[1],match[1]
        if parsed.hostname=='t.bilibili.com':
            match=re.fullmatch(r'/([1-9][0-9]{0,31})/?',parsed.path)
            if match:return 'https://www.bilibili.com/opus/'+match[1],match[1]
    except (ValueError,TypeError):pass
    return None

class OpusLeaf:
    def __init__(self,fetcher,locators,clock):
        self.fetcher,self.locators,self.clock=fetcher,locators,clock;self.resolution=None;self.plan=None
    def _bytes(self,stage):
        import os,stat
        from .fetch import fingerprint
        self.fetcher.verify(stage);root_fd=self.fetcher._root_fd()
        try:
            fd=os.open(stage.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=root_fd)
            with os.fdopen(fd,'rb') as stream:
                before=os.fstat(stream.fileno())
                if not stat.S_ISREG(before.st_mode) or fingerprint(before)!=stage.fingerprint:raise ValueError('staged_file_changed')
                body=stream.read(MAX_PAGE+1)
                if fingerprint(os.fstat(stream.fileno()))!=stage.fingerprint:raise ValueError('staged_file_changed')
            if len(body)!=stage.bytes or len(body)>MAX_PAGE or hashlib.sha256(body).hexdigest()!=stage.sha256:raise ValueError('staged_file_changed')
            self.fetcher.verify(stage);return body
        finally:os.close(root_fd)
    def resolve(self,url,ctx):
        import os
        from datetime import timedelta
        from .contracts import Candidate,LinkResolution,LINK_TTL_SECONDS,SHARE_TTL_SECONDS
        from .fetch import SecureFetcher,open_transport
        from .providers.bilibili import _text,_timestamp,_expiry
        selected=select_url(url)
        if selected is None:raise ValueError('opus_url_unsupported')
        canonical,source_id=selected;now=self.clock();end=(now+timedelta(seconds=LINK_TTL_SECONDS)).isoformat()
        os.close(self.fetcher._root_fd())
        parent=self
        class SameSource:
            def open_with_deadline(self,url,addresses,*,deadline=None):return self.open(url,addresses,deadline=deadline)
            def open(self,url,addresses,*,deadline=None):
                current=select_url(url)
                if current is None or current[1]!=source_id:raise ValueError('opus_redirect_identity_mismatch')
                return open_transport(parent.fetcher.transport,url,addresses,deadline)
        reader=SecureFetcher(self.fetcher.root,resolver=self.fetcher.resolver, fake_ip_range=getattr(self.fetcher, 'fake_ip_range', None),transport=SameSource(),clock=self.fetcher.clock,
            max_bytes=min(self.fetcher.max_bytes,MAX_PAGE),max_redirects=self.fetcher.max_redirects,deadline=self.fetcher.deadline,cancel_event=self.fetcher.cancel_event)
        reader.root_identity=self.fetcher.root_identity;os.close(reader._root_fd())
        request=Candidate('opus-internal','web','text/html',None,'locator:opus-internal',end)
        stage=reader.fetch(request,canonical)
        try:
            body=self._bytes(stage);plan=parse_original(body,source_id);self.fetcher._check_deadline()
            mime=stage.response_media_type
            if mime not in ('text/html','application/json'):raise ValueError('opus_original_mime_unknown')
            source=Candidate('original_page','web',mime,source_id+'-original_page.'+('json' if mime=='application/json' else 'html'),
                'locator:pending',end)
            specs=[(source,canonical)]
            for asset in plan['assets']:
                raw=asset['url'];mime=asset['mime']
                if not raw or not mime or safe_url(raw,ephemeral=True).scheme!='https':plan['missing_reasons'].append('image_source_unresolved');continue
                expiry=_expiry(raw,now)
                if expiry is None:plan['missing_reasons'].append('image_source_expired');continue
                if len(specs)>=64:plan['missing_reasons'].append('candidate_contract_limit');continue
                extension={'image/jpeg':'jpg','image/png':'png','image/webp':'webp','image/gif':'gif'}[mime]
                specs.append((Candidate(asset['candidate_id'],'image',mime,source_id+'-'+asset['asset_id']+'.'+extension,'locator:pending',expiry.isoformat()),raw))
            result=LinkResolution('bilibili',source_id,canonical,'web',_text(plan['title']),_text(plan['author']),_timestamp(plan['published_at']),
                'public',now.isoformat(),(now+timedelta(seconds=SHARE_TTL_SECONDS)).isoformat(),tuple(c for c,_ in specs))
            result.validate()
            from dataclasses import replace
            issued=tuple(replace(c,locator=self.locators.issue(raw,c.expires_at)) for c,raw in specs)
            result=replace(result,candidates=issued);self.fetcher.bind_capture(issued[0],canonical,stage);stage=None
            plan['missing_reasons']=list(dict.fromkeys(plan['missing_reasons']));self.resolution,self.plan=result,plan
            return result
        finally:
            if stage is not None:reader.discard(stage)
    def describe_candidates(self,resolution):
        return {c.candidate_id:dict(asset_id=c.candidate_id,role='evidence' if c.candidate_id=='original_page' else 'content',priority=100)
            for c in resolution.candidates}
    def describe_original(self,resolution,candidate,stage):
        if candidate.candidate_id!='original_page':return None
        if resolution!=self.resolution or candidate not in resolution.candidates:raise ValueError('opus_original_binding_invalid')
        description=original_completeness(self._bytes(stage),resolution.source_id)
        if self.plan['source_snapshot_sha256']!=stage.sha256:raise ValueError('staged_file_changed')
        description['missing_reasons']=list(dict.fromkeys(description['missing_reasons']+self.plan['missing_reasons']))
        return description
