"""Trusted host configuration and a fixed, non-network Node renderer probe."""
import os,time
from pathlib import Path

def configured_node(value):
    if value is None or value=='':return None
    if type(value) is not str or not value or any(ord(c)<32 or ord(c)==127 for c in value):
        raise ValueError('article_node_config_invalid')
    path=Path(value)
    if not path.is_absolute() or not path.is_file() or not os.access(path,os.X_OK):
        raise ValueError('article_node_config_invalid')
    return str(path.resolve())

def probe_node(value,*,deadline=None):
    from adapters.link_intake.x_content import render_article
    node=configured_node(value)
    article=dict(content=dict(blocks=[dict(key='probe',type='unstyled',text='LINK12_NODE_PROBE',data={},inlineStyleRanges=[],entityRanges=[])],entityMap=[]),media_entities=[])
    result=render_article(article,[],node_binary=node,deadline=deadline if deadline is not None else time.monotonic()+5)
    if 'LINK12_NODE_PROBE' not in result:raise ValueError('article_node_probe_invalid')
    return dict(status='ok',scope='fixed_local_json_renderer')
