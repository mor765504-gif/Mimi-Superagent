"""Pure adapters for native Instagram posts and Bilibili opus offline files."""
from html import escape
from adapters.link_intake import instagram_content,bilibili_opus
from adapters.link_intake.wechat_content import validate_asset_paths

class InstagramDocument:
    parse_original=staticmethod(instagram_content.parse_original)
    original_completeness=staticmethod(instagram_content.original_completeness)
    @staticmethod
    def to_markdown(parsed):
        return '# Instagram '+parsed['source_id']+'\n\n'+escape(parsed.get('caption') or '',quote=False)+'\n\n'+''.join(
            '['+a['kind']+' '+str(a['position'])+']('+a['asset_id']+')\n\n' for a in parsed['assets'] if a['role']=='content')
    @staticmethod
    def render_offline(parsed,asset_paths):
        validate_asset_paths(asset_paths);rows=[];missing=[]
        for a in parsed['assets']:
            path=asset_paths.get(a['asset_id'])
            if path is None:missing.append(a['asset_id']);rows.append('<p>[missing '+escape(a['asset_id'])+']</p>')
            elif a['kind']=='image':rows.append('<img src="'+escape(path,quote=True)+'" alt="'+escape(a['asset_id'])+'">')
            else:rows.append('<video controls src="'+escape(path,quote=True)+'"></video>')
        return _html(parsed.get('caption') or '',rows,missing)

class OpusDocument:
    parse_original=staticmethod(bilibili_opus.parse_original)
    original_completeness=staticmethod(bilibili_opus.original_completeness)
    to_markdown=staticmethod(bilibili_opus.render_markdown)
    @staticmethod
    def render_offline(parsed,asset_paths):
        validate_asset_paths(asset_paths);rows=[];missing=[]
        for block in parsed['blocks']:
            if block['kind']=='image':
                for aid in block['assets']:
                    path=asset_paths.get(aid)
                    if path:rows.append('<img src="'+escape(path,quote=True)+'" alt="'+escape(aid)+'">')
                    else:missing.append(aid);rows.append('<p>[missing '+escape(aid)+']</p>')
            else:rows.append('<pre>'+escape(bilibili_opus.render_markdown(dict(parsed,blocks=[block],title='')) )+'</pre>')
        return _html(parsed.get('title') or 'Opus',rows,missing)

def _html(text,rows,missing):
    return dict(html='<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; img-src \'self\'; media-src \'self\'; base-uri \'none\'; form-action \'none\'"></head><body><pre>'+escape(text)+'</pre>'+''.join(rows)+'</body></html>',missing_asset_ids=missing)
