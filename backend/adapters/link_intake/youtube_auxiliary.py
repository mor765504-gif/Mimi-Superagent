"""Pure pre-clean yt-dlp info plan; no networking/download/playlist traversal.

Field contract: yt-dlp 2026.08.19 (3a08beaf...), YoutubeIE and YoutubeDL.
All locators remain host-private; the caller fetches actual original bytes using
its existing policy/deadline. Inline converted data and translated URLs are not
source subtitles. Empty extractor dictionaries alone do not prove absence.
"""
import math
import re
from urllib.parse import parse_qs,urlsplit
from .contracts import safe_url

_FORMATS={'json':('application/json','json'),'json3':('application/json','json')}
_STATES={'unknown','unqueried','available','absent','login_required','unavailable'}

def _duration(value):
    return value if type(value) in (int,float) and math.isfinite(value) and value>0 else None

def _token(value):
    return value if type(value) is str and re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}',value) else None

def _language(value):
    if type(value) is not str:return None
    value=re.sub(r'-orig$','',value,flags=re.I)
    if not re.fullmatch(r'[A-Za-z]{2,3}(?:-[A-Za-z0-9]{1,8})*',value):return None
    parts=value.split('-')
    return '-'.join([parts[0].lower()]+[p.title() if len(p)==4 and p.isalpha() else
        p.upper() if len(p)==2 and p.isalpha() else p.lower() for p in parts[1:]])

def selected_audio(info):
    """Actual selected format only; available formats are not selected tracks."""
    rows=info.get('requested_formats')
    if not isinstance(rows,list):
        downloads=info.get('requested_downloads')
        if isinstance(downloads,list):
            rows=[]
            for row in downloads:
                if isinstance(row,dict):rows.extend(row.get('requested_formats') or [row])
        elif info.get('url'):rows=[info]
        else:rows=[]
    tracks=[r for r in rows if isinstance(r,dict) and _token(r.get('acodec')) and r.get('acodec') not in ('none','unknown')]
    if len(tracks)!=1:return None
    row=tracks[0]
    return dict(format_id=_token(row.get('format_id')),language=_language(row.get('language')),
        role=row.get('audio_role') if row.get('audio_role') in ('original','dub','description','default') else None,
        channels=row.get('audio_channels') if type(row.get('audio_channels')) is int and row['audio_channels']>0 else None)

def _subtitle_plan(info,*,source,source_id,duration=None,subtitle_query_status=None,max_languages=16):
    if subtitle_query_status is not None and subtitle_query_status not in _STATES:raise ValueError('subtitle_state_invalid')
    if type(max_languages) is not int or not 1<=max_languages<=32:raise ValueError('subtitle_limit_invalid')
    catalog={};missing=[];unsupported=set()
    for field,origin in [('subtitles','native'),('automatic_captions','platform_auto')]:
        collection=info.get(field)
        if not isinstance(collection,dict):continue
        for raw_language,rows in collection.items():
            if raw_language in ('danmaku','live_chat'):continue
            language=_language(raw_language)
            if language is None:
                missing.append('subtitle_language_unknown');continue
            # A language made exclusively of explicit translations is excluded;
            # malformed/no-original rows remain a real missing language.
            untranslated=[]
            for row in rows if isinstance(rows,list) else [None]:
                if isinstance(row,dict) and isinstance(row.get('url'),str):
                    try:
                        if 'tlang' in parse_qs(urlsplit(row['url']).query,keep_blank_values=True,max_num_fields=100):continue
                    except (ValueError,TypeError):pass
                untranslated.append(row)
            if not untranslated:continue
            choices=catalog.setdefault(language,[])
            for row in untranslated:
                if not isinstance(row,dict) or 'data' in row:continue
                fmt=_FORMATS.get(row.get('ext'))
                if fmt is None:
                    if isinstance(row.get('url'),str):unsupported.add(language)
                    continue
                try:
                    parsed=safe_url(row.get('url'),ephemeral=True)
                    if parsed.scheme!='https':continue
                except (ValueError,TypeError):continue
                row_origin=row.get('_origin',origin)
                if row_origin not in (None,'native','platform_auto'):row_origin=None
                rank=(row_origin=='native',fmt[0]=='application/json',row.get('ext')=='json')
                choices.append((rank,dict(source=source,source_id=source_id,language=language,origin=row_origin,
                    kind='text',mime=fmt[0],extension=fmt[1],locator=row['url'],
                    asset_id='subtitle-'+language,role='content',duration=_duration(duration))))
    subtitles=[]
    for language,choices in sorted(catalog.items()):
        if not choices:
            missing.append('unsupported_original_mime' if language in unsupported else 'subtitle_original_unavailable');continue
        if len(subtitles)>=max_languages:missing.append('subtitle_language_limit');continue
        subtitles.append(max(choices,key=lambda r:r[0])[1])
        if subtitles[-1]['origin'] is None:missing.append('subtitle_origin_unknown')
    seen='subtitles' in info or 'automatic_captions' in info
    state=subtitle_query_status or ('unknown' if seen else 'unqueried')
    if catalog and state=='absent':raise ValueError('subtitle_state_conflict')
    if state=='login_required':subtitles=[];expected=None;missing.append('subtitle_login_required')
    elif state=='absent':expected=0
    elif catalog:
        expected=len(catalog) if state=='available' else None
        if state!='available':missing.append('subtitle_catalog_unconfirmed')
    else:expected=None;missing.append('subtitle_'+state)
    return dict(subtitles=subtitles,expected_subtitles=expected,subtitle_query_status=state,
        missing_reasons=list(dict.fromkeys(missing)))

def describe(info,requested_url,*,subtitle_query_status=None,max_languages=16):
    from .providers.youtube import _identity
    if not isinstance(info,dict):raise ValueError('youtube_info_invalid')
    video_id,_=_identity(requested_url)
    if info.get('id')!=video_id:raise ValueError('source_id_mismatch')
    if info.get('_type','video')!='video' or info.get('entries') is not None:raise ValueError('playlist_not_allowed')
    if info.get('extractor_key') not in (None,'Youtube'):raise ValueError('extractor_not_allowed')
    plan=_subtitle_plan(info,source='youtube',source_id=video_id,duration=info.get('duration'),
        subtitle_query_status=subtitle_query_status,max_languages=max_languages)
    plan.update(schema='link12-auxiliary-private-v1',source='youtube',source_id=video_id,
        scope=dict(video_id=video_id,expand_playlist=False),selected_audio=selected_audio(info))
    return plan

# Conversion runs only after the caller has adopted these actual original JSON
# bytes. It is derived text, never a replacement for a missing native subtitle.
def validate_subtitle(raw,source):
    import copy,hashlib,json
    if type(raw) is not bytes or not 0<len(raw)<=2*1024*1024:raise ValueError('subtitle_json_invalid')
    def unique(pairs):
        result={}
        for key,value in pairs:
            if key in result:raise ValueError('subtitle_json_invalid')
            result[key]=value
        return result
    try:data=json.loads(raw.decode('utf-8-sig'),object_pairs_hook=unique,
        parse_constant=lambda _:(_ for _ in ()).throw(ValueError('subtitle_json_invalid')))
    except (ValueError,UnicodeError,RecursionError):raise ValueError('subtitle_json_invalid') from None
    if not isinstance(data,dict):raise ValueError('subtitle_schema_unknown')
    rows=data.get('body' if source=='bilibili' else 'events' if source=='youtube' else None)
    if not isinstance(rows,list) or len(rows)>20000:raise ValueError('subtitle_schema_unknown')
    cues=[];unknown=[];missing=[]
    def number(value):return type(value) in (int,float) and math.isfinite(value) and 0<=value<10**12
    for row in rows:
        if not isinstance(row,dict):unknown.append(copy.deepcopy(row));continue
        if source=='bilibili':
            start,end,text=row.get('from'),row.get('to'),row.get('content')
            if not number(start) or not number(end) or end<start or type(text) is not str:raise ValueError('subtitle_timing_invalid')
            cues.append(dict(start_ms=round(start*1000),end_ms=round(end*1000),text=text))
        else:
            if not isinstance(row.get('segs'),list):
                if not set(row)<={'tStartMs','id','wpWinPosId','wsWinStyleId','wWinId','aAppend','dDurationMs'}:unknown.append(copy.deepcopy(row))
                continue
            start,duration=row.get('tStartMs'),row.get('dDurationMs')
            if not number(start) or (duration is not None and not number(duration)):raise ValueError('subtitle_timing_invalid')
            strings=[]
            for segment in row['segs']:
                if not isinstance(segment,dict) or type(segment.get('utf8')) is not str:unknown.append(copy.deepcopy(segment));continue
                strings.append(segment['utf8'])
            if duration is None:missing.append('subtitle_timing_unknown')
            cues.append(dict(start_ms=round(start),end_ms=None if duration is None else round(start+duration),text=''.join(strings)))
    if unknown:missing.append('subtitle_schema_partial')
    return dict(source=source,mime='application/json',source_sha256=hashlib.sha256(raw).hexdigest(),
        status='partial' if missing else 'ok',cues=cues,cue_count=len(cues),unknown_nodes=unknown,missing_reasons=list(dict.fromkeys(missing)))

def derive_subtitle(raw,source,*,output='srt'):
    if output not in ('srt','vtt'):raise ValueError('subtitle_output_invalid')
    result=validate_subtitle(raw,source);blocks=[]
    def stamp(value):
        hours,rest=divmod(value,3600000);minutes,rest=divmod(rest,60000);seconds,millis=divmod(rest,1000)
        return f'{hours:02d}:{minutes:02d}:{seconds:02d}'+(',' if output=='srt' else '.')+f'{millis:03d}'
    for cue in result['cues']:
        if cue['end_ms'] is None:continue
        index=str(len(blocks)+1)+'\n' if output=='srt' else ''
        import html
        # Both cue formats use blank lines as block delimiters. Preserve each
        # logical blank line as an invisible nonempty WORD JOINER line; retain
        # exact native text alongside the derived rendering for readback.
        payload=html.escape(cue['text'].replace('\r\n','\n').replace('\r','\n'),quote=False)
        payload='\n'.join(line if line.strip() else '\u2060'+line for line in payload.split('\n'))
        blocks.append(index+stamp(cue['start_ms'])+' --> '+stamp(cue['end_ms'])+'\n'+payload)
    return dict(text=('WEBVTT\n\n' if output=='vtt' else '')+'\n\n'.join(blocks)+('\n' if blocks else ''),
        derived=True,representation='derived_subtitle',format=output,mime='text/vtt' if output=='vtt' else 'application/x-subrip',
        source_sha256=result['source_sha256'],source_cues=result['cues'],
        text_policy=['literal_markup_html_escaped','cue_blank_lines_encoded','line_endings_normalized_lf'],
        status=result['status'],missing_reasons=result['missing_reasons'])
