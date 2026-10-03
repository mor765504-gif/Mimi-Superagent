"""Restricted semantic results, deterministic layout, and Lark card rendering.

No trusted routing fields or arbitrary Card JSON are accepted from the model.
"""
from dataclasses import dataclass
import re
from feishu_card_style import style_tokens, tile_color, validate_url, source_label

STATES=('ok','maybe','todo','bad','info')
ATTENTION=frozenset(('maybe','todo','bad'))


class DetailDocumentRequired(ValueError):pass


@dataclass(frozen=True)
class Row:
    id: str
    title: str
    subtitle: str = ''
    tile: str = ''
    status_class: str = 'todo'
    status_text: str = '待查'
    source_url: str = ''


@dataclass(frozen=True)
class Group:
    id: str
    title: str
    rows: tuple


@dataclass(frozen=True)
class Button:
    id: str
    label: str
    kind: str


@dataclass(frozen=True)
class ResultView:
    conclusion: str
    groups: tuple
    question: str = ''
    buttons: tuple = ()
    detail_document_url: str = ''


def _mapping(value, allowed, required):
    if not isinstance(value,dict) or set(value)-set(allowed) or not set(required)<=set(value):
        raise ValueError('invalid_semantic_fields')
    return value


def _text(value, limit, *, optional=False):
    if optional and value is None:return ''
    if not isinstance(value,str) or len(value)>limit or (not optional and not value.strip()) or any(ord(c)<32 and c!='\n' for c in value):
        raise ValueError('invalid_text')
    return value


def _ident(value):
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}',value):raise ValueError('invalid_id')
    return value


def validate_result(payload):
    p=_mapping(payload, ('conclusion','groups','question','buttons','detail_document_url'), ('conclusion','groups'))
    conclusion=_text(p['conclusion'],20)
    if any(x in conclusion for x in ('\n','。','**','##')):raise ValueError('one_line_conclusion_required')
    if not isinstance(p['groups'],list) or len(p['groups'])>30:raise ValueError('invalid_groups')
    groups=[]; ids=set(); tile_presence=[]; total=0
    for raw in p['groups']:
        g=_mapping(raw,('id','title','rows'),('id','rows')); gid=_ident(g['id'])
        if gid in ids:raise ValueError('duplicate_id')
        ids.add(gid)
        if not isinstance(g['rows'],list) or not g['rows']:raise ValueError('nonempty_rows_required')
        rows=[]
        for raw_row in g['rows']:
            r=_mapping(raw_row,Row.__dataclass_fields__,('id','title','status_class','status_text'))
            rid=_ident(r['id'])
            if rid in ids:raise ValueError('duplicate_id')
            ids.add(rid)
            st=r['status_class']
            if st not in STATES:raise ValueError('invalid_status_class')
            tile=_text(r.get('tile',''),4,optional=True)
            if tile and not re.fullmatch(r'(?:[A-Z]{1,4}|[\u3400-\u9fff]{1,2})',tile):raise ValueError('invalid_tile')
            tile_presence.append(bool(tile));url=r.get('source_url') or ''
            if url:validate_url(url)
            rows.append(Row(rid,_text(r['title'],512),_text(r.get('subtitle',''),512,optional=True),tile,st,_text(r['status_text'],4),url))
            total+=1
            if total>300:raise ValueError('result_too_large')
        groups.append(Group(gid,_text(g.get('title',''),80,optional=True),tuple(rows)))
    if tile_presence and any(tile_presence) and not all(tile_presence):raise ValueError('mixed_tiles')
    buttons=[]; primary=0
    raw_buttons=p.get('buttons') or []
    if not isinstance(raw_buttons,list) or len(raw_buttons)>3:raise ValueError('invalid_buttons')
    for raw in raw_buttons:
        b=_mapping(raw,Button.__dataclass_fields__,Button.__dataclass_fields__)
        bid=_ident(b['id']);label=_text(b['label'],5);kind=b['kind']
        if bid in ids or label.startswith(('/','!')) or label in ('好的','确定') or '\n' in label:raise ValueError('invalid_button')
        ids.add(bid)
        if kind not in ('primary','secondary','danger'):raise ValueError('invalid_button_kind')
        if kind=='danger' and not any(x in label for x in ('取消','删除')):raise ValueError('danger_requires_delete_or_cancel')
        primary+=kind=='primary'
        buttons.append(Button(bid,label,kind))
    if primary>1 or (primary and buttons[0].kind!='primary'):raise ValueError('primary_must_be_first')
    question=_text(p.get('question'),100,optional=True)
    if question and (not question.endswith(('？','?')) or '\n' in question):raise ValueError('single_question_required')
    doc=p.get('detail_document_url') or ''
    if doc:validate_url(doc)
    return ResultView(conclusion,tuple(groups),question,tuple(buttons),doc)


def should_present(view):
    return bool(view.buttons) or any(len(g.rows)>=3 for g in view.groups)


def split_visible_rows(rows):
    ordered=tuple(r for r in rows if r.status_class in ATTENTION)+tuple(r for r in rows if r.status_class not in ATTENTION)
    if len(ordered)<=6:return ordered,()
    count=max(5,sum(r.status_class in ATTENTION for r in ordered))
    return ordered[:count],ordered[count:]


def build_layout(view, choice=None):
    if not isinstance(view,ResultView):raise ValueError('validated_view_required')
    choice=choice or {'state':'available'}
    state=choice.get('state')
    if state not in ('available','selected','text_replied'):raise ValueError('invalid_choice')
    if state=='selected' and choice.get('chosen_button_id') not in {b.id for b in view.buttons}:raise ValueError('invalid_selection')
    counts={s:sum(r.status_class==s for g in view.groups for r in g.rows) for s in STATES}
    total=sum(counts.values())
    if total>30 and not view.detail_document_url:raise DetailDocumentRequired('existing_document_required')
    stats=[] if counts['info'] or sum(bool(v) for v in counts.values())<2 else [{'count':counts[s],'status_class':s} for s in STATES[:-1] if counts[s]]
    def row(r):
        return dict(id=r.id,title=r.title,subtitle=r.subtitle,tile=r.tile,tile_color=tile_color(r.tile),status_class=r.status_class,status_text=r.status_text,source_url=r.source_url or None,source_label=source_label(r.source_url) if r.source_url else None,source_icon='right_outlined' if r.source_url else None,title_lines=1,subtitle_lines=1)
    groups=[]
    if total<=30:
        for g in view.groups:
            visible,hidden=split_visible_rows(g.rows)
            groups.append(dict(id=g.id,title=g.title,visible=[row(r) for r in visible],hidden=[row(r) for r in hidden]))
    note=''
    if state=='text_replied':note='已在对话中回复'
    if state=='selected':
        at=choice.get('selected_at','')
        if not re.fullmatch(r'\d{2}:\d{2}',at):raise ValueError('selection_time_required')
        note='已选择 · '+at
    return dict(format='assisthub.ui.layout.v1',conclusion=view.conclusion,statistics=stats,groups=groups,row_count=total,detail_document_url=view.detail_document_url or None,question=view.question,button_layout='vertical' if len(view.buttons)==3 else 'horizontal',choice_note=note,buttons=[dict(id=b.id,label=b.label,kind=b.kind,enabled=state=='available',icon='done_outlined' if b.id==choice.get('chosen_button_id') else None) for b in view.buttons])


class CardLimitExceeded(ValueError):pass


def card_metrics(card):
    """Count all tagged components, including text and icons, plus container depth."""
    containers={'interactive_container','collapsible_panel','column_set','column','form'}
    def walk(x,depth=0,tag_depth=0):
        if isinstance(x,dict):
            tagged='tag' in x
            next_depth=depth+int(x.get('tag') in containers)
            next_tag=tag_depth+int(tagged)
            children=[walk(v,next_depth,next_tag) for v in x.values()]
            return (int(tagged)+sum(c[0] for c in children),max([next_depth]+[c[1] for c in children]),max([next_tag]+[c[2] for c in children]))
        if isinstance(x,list):
            children=[walk(v,depth,tag_depth) for v in x]
            return (sum(c[0] for c in children),max([depth]+[c[1] for c in children]),max([tag_depth]+[c[2] for c in children]))
        return 0,depth,tag_depth
    count,depth,tag_depth=walk(card)
    return dict(components=count,container_depth=depth,tag_depth=tag_depth)


def render_result(view, choice=None, capabilities=None):
    # capabilities is supplied only by the host. Model payload cannot select fallbacks
    # or callback routing; callback values contain identifiers, never button labels.
    from feishu_card_style import plain, container, icon, panel, rich_text
    import html
    layout=build_layout(view,choice);caps=capabilities or {}
    def capsule(text, background='cus-group', color='cus-text-2'):
        return container([rich_text(text,'cus-sub',color)],background=background,radius='10px',padding='2px 9px',width='auto')
    def row(r):
        elems=[]
        if r['tile']:
            elems.append(container([rich_text(r['tile'],'cus-tile','white',align='center')],background='cus-tile-'+r['tile_color'],radius='7px',width='28px',height='28px'))
        texts=[plain(r['title'])]
        if r['subtitle']:texts.append(plain(r['subtitle'],'cus-sub','cus-text-2'))
        # fill means the full card width here, not the remaining row width.
        elems.append(container(texts,spacing='2px',width='auto'))
        elems.append(capsule(r['status_text'],'cus-'+r['status_class']+'-bg','cus-'+r['status_class']+'-fg'))
        if r['source_url']:elems.append(plain('','cus-sub','cus-text-3',width='auto',icon=icon('right_outlined')))
        behaviors=[{'type':'open_url','default_url':r['source_url']}] if r['source_url'] else []
        node=container(elems,direction='horizontal',padding='8px 0px',spacing='10px',behaviors=behaviors)
        if r['source_url']:node['hover_tips']={'tag':'plain_text','content':'打开来源'}
        return node
    # plain_text has no font-weight field. This is the explicitly documented §7.5
    # markdown title fallback; client size/appearance remain U5 acceptance.
    elements=[{'tag':'markdown','content':'**'+html.escape(view.conclusion).replace('*','&#42;')+'**'}]
    if layout['statistics']:
        words={'ok':'已确认','maybe':'八成','todo':'待查','bad':'出错'}
        elements.append(container([capsule(str(s['count'])+' '+words[s['status_class']]) for s in layout['statistics']],direction='horizontal',spacing='8px',padding='8px 0px 14px 0px'))
    for g in layout['groups']:
        if g['title']:elements.append(plain(g['title'],'cus-sub','cus-text-3'))
        items=[]
        for i,r in enumerate(g['visible']):
            if i:items.append({'tag':'hr','margin':'0px 0px 0px 38px'})
            items.append(row(r))
        if g['hidden']:
            hidden=[]
            for i,r in enumerate(g['hidden']):
                if i:hidden.append({'tag':'hr','margin':'0px 0px 0px 38px'})
                hidden.append(row(r))
            items.append(panel('其余 %d 项'%len(g['hidden']),hidden))
        elements.append(container(items,background='cus-group',radius='12px',padding='4px 12px'))
    if not layout['groups'] and layout['detail_document_url']:
        elements.append({'tag':'markdown','content':'明细太长，整理成文档了 · [打开明细](%s)'%view.detail_document_url})
    if view.question:elements.append(plain(view.question))
    buttons=[]
    for b in layout['buttons']:
        bg='cus-btn' if b['kind']=='primary' else 'cus-group'
        color='cus-btn-text' if b['kind']=='primary' else ('cus-bad-fg' if b['kind']=='danger' else 'default')
        if not b['enabled'] and not b['icon']:color='cus-text-3';bg='cus-group'
        node=container([plain(b['label'],color=color,width='auto',icon=icon(b['icon'],color) if b['icon'] else None)],background=bg,radius='16px',padding='7px 16px',width='fill' if layout['button_layout']=='vertical' else 'auto')
        bound=isinstance(caps.get('card_id'),str) and bool(caps['card_id']) and type(caps.get('revision')) is int
        node['disabled']=not b['enabled'] or not bound
        node['disabled_tips']={'tag':'plain_text','content':'已经选过了' if not b['enabled'] else '暂不可选'}
        if bound:
            node['behaviors']=[{'type':'callback','value':dict(namespace='assisthub.ui.v1',card_id=caps['card_id'],revision=caps['revision'],button_id=b['id'])}]
        buttons.append(node)
    if buttons:elements.append(container(buttons,direction=layout['button_layout'],spacing='8px',padding='10px 0px 0px 0px'))
    if layout['choice_note']:elements.append(plain(layout['choice_note'],'cus-sub','cus-text-3'))
    card={'schema':'2.0','config':{'update_multi':True,'width_mode':'default','summary':{'content':view.conclusion},'style':style_tokens()},'body':{'padding':'16px 14px 14px 14px','elements':elements}}
    metrics=card_metrics(card)
    if metrics['components']>200 or metrics['container_depth']>5:
        if view.detail_document_url:
            reduced=ResultView(view.conclusion,(),view.question,view.buttons,view.detail_document_url)
            return render_result(reduced,choice,caps)
        raise CardLimitExceeded('component_budget_exceeded:'+str(metrics))
    return card
