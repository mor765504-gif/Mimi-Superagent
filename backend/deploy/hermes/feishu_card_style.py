"""Approved visual tokens and stable, deterministic category colours.

Token data is from VISUAL_SPEC v1; field compatibility is tracked separately.
"""
import copy
import hashlib
from urllib.parse import urlsplit

COLORS = {
    'cus-group': ('rgba(120,120,128,0.08)', 'rgba(118,118,128,0.18)'),
    'cus-text-2': ('rgba(60,60,67,0.62)', 'rgba(235,235,245,0.60)'),
    'cus-text-3': ('rgba(60,60,67,0.42)', 'rgba(235,235,245,0.36)'),
    'cus-ok-fg': ('#248A3D', '#30D158'), 'cus-ok-bg': ('rgba(52,199,89,0.16)', 'rgba(48,209,88,0.18)'),
    'cus-maybe-fg': ('#B25000', '#FFB340'), 'cus-maybe-bg': ('rgba(255,149,0,0.18)', 'rgba(255,159,10,0.20)'),
    'cus-todo-fg': ('rgba(60,60,67,0.62)', 'rgba(235,235,245,0.60)'), 'cus-todo-bg': ('rgba(120,120,128,0.14)', 'rgba(118,118,128,0.28)'),
    'cus-bad-fg': ('#D70015', '#FF6961'), 'cus-bad-bg': ('rgba(255,59,48,0.14)', 'rgba(255,69,58,0.20)'),
    'cus-info-fg': ('#0062CC', '#64B5FF'), 'cus-info-bg': ('rgba(0,122,255,0.12)', 'rgba(10,132,255,0.22)'),
    'cus-btn': ('#1C1C1E', '#F2F2F7'), 'cus-btn-text': ('#FFFFFF', '#1C1C1E'),
    # Lark paints a nested interactive_container's 'default' background grey.
    'cus-clear': ('rgba(0,0,0,0)', 'rgba(0,0,0,0)'),
}
TILES = {'teal': ('#30B0C7', '#40C8E0'), 'indigo': ('#5856D6', '#5E5CE6'),
         'orange': ('#FF9500', '#FF9F0A'), 'pink': ('#FF2D55', '#FF375F'),
         'green': ('#34C759', '#30D158'), 'blue': ('#007AFF', '#0A84FF'),
         'purple': ('#AF52DE', '#BF5AF2'), 'graphite': ('#8E8E93', '#98989D')}


def style_tokens():
    color={k: {'light_mode': light, 'dark_mode': dark} for k,(light,dark) in COLORS.items()}
    color.update({'cus-tile-'+k: {'light_mode': light,'dark_mode': dark} for k,(light,dark) in TILES.items()})
    return {'color': color, 'text_size': {
        'cus-title': {'default':'heading-4','pc':'heading-4','mobile':'heading-3'},
        'cus-body': {'default':'normal','pc':'normal','mobile':'normal'},
        'cus-sub': {'default':'notation','pc':'notation','mobile':'notation'},
        'cus-tile': {'default':'x-small','pc':'x-small','mobile':'x-small'},
    }}


def tile_color(text):
    import unicodedata
    normalized=unicodedata.normalize('NFKC', str(text or '')).strip().upper()
    if normalized in ('','其他','未知','OTHER','UNKNOWN'):return 'graphite'
    palette=tuple(TILES)[:-1]
    return palette[int.from_bytes(hashlib.sha256(normalized.encode()).digest()[:8],'big') % len(palette)]


def validate_url(url):
    if not isinstance(url,str) or any(ord(c)<33 for c in url):raise ValueError('invalid_url')
    parsed=urlsplit(url)
    if parsed.scheme not in ('https','http') or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError('http_source_url_required')
    # A malformed port is an invalid link, not a label truncation case.
    parsed.port
    return url


def source_label(url):
    parsed=urlsplit(validate_url(url))
    return parsed.netloc + parsed.path[:80]


def plain(content, size='cus-body', color='default', lines=1, align='left', width='fill', icon=None):
    node={'tag':'div','width':width,'text':{'tag':'plain_text','content':content,'text_size':size,'text_color':color,'text_align':align,'lines':lines}}
    if icon:node['icon']=icon
    return node


def container(elements, *, direction='vertical', background='cus-clear', radius='0px', padding='0px', width='fill', height='auto', spacing='0px', behaviors=None):
    return {'tag':'interactive_container','direction':direction,'background_style':background,'corner_radius':radius,'padding':padding,'width':width,'height':height,'horizontal_spacing':spacing,'vertical_spacing':spacing,'horizontal_align':'left','vertical_align':'center','elements':elements,'behaviors':behaviors or []}


def icon(token,color='cus-text-3'):
    return {'tag':'standard_icon','token':token,'color':color}


def panel(title, elements, *, token='down_outlined', color='cus-text-3'):
    # JSON 2.0 defaults to transparent; the literal "transparent" is not a color enum.
    return {'tag':'collapsible_panel','expanded':False,'padding':'0px','header':{'title':{'tag':'plain_text','content':title},'icon':dict(icon(token,color),size='20px 20px'),'icon_position':'right','icon_expanded_angle':180,'padding':'0px','vertical_align':'center'},'elements':elements}


def rich_text(content, size='cus-sub', color='default', align='left', icon_value=None):
    import html
    import re
    escaped=re.sub(r'([\\`*_{}\[\]()#+.!|~])',r'\\\1',html.escape(content))
    node={'tag':'markdown','content':"<font color='%s'>%s</font>"%(color,escaped),'text_size':size,'text_align':align}
    if icon_value:node['icon']=icon_value
    return node
