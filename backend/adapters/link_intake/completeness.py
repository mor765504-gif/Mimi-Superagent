"""Host-only logical asset budgets and conservative public completeness receipts.

Provider hints describe asset identity/rendition priority; they are not model
options. Unknown fields/counts stay unknown. Neither file count nor wire evidence
proves that the source content is complete or that media is decodable.
"""
import re

DIMENSIONS=('text','media','attachments')
STATES=frozenset(('complete','partial','unavailable','unknown'))
MAX_TOTAL_BYTES=100*1024*1024


def plan_candidates(resolution,locators,binding,*,hints=None,content_limit=32,evidence_limit=2,cover_limit=2):
    rows=resolution.candidates;by_id={c.candidate_id:c for c in rows}
    if hints is not None and (type(hints) is not dict or not set(hints)<=set(by_id)):
        raise ValueError('candidate_hints_invalid')
    groups={};roles={};positions={}
    for c in rows:
        hint=(hints or {}).get(c.candidate_id)
        if hint is not None:
            if (type(hint) is not dict or set(hint)!={'asset_id','role','priority'}
                    or type(hint['asset_id']) is not str or not 0<len(hint['asset_id'])<=128
                    or hint['role'] not in ('content','evidence','cover')
                    or type(hint['priority']) is not int or not 0<=hint['priority']<=100):
                raise ValueError('candidate_hint_invalid')
            role=hint['role'];key=(role,hint['asset_id']);priority=hint['priority']
        else:
            role=('evidence' if c.mime in ('text/html','application/json')
                  or c.kind in ('web','conversation') and c.mime=='text/plain'
                  else 'cover' if resolution.kind in ('video','audio') and c.kind=='image'
                  and re.match(r'^(cover|poster)(?:$|[-_])',c.candidate_id) else 'content')
            # Never strip signed parameters or guess that different crops match.
            key=(role,c.kind,c.mime,locators.resolve(c.locator,binding=binding));priority=0
        roles[c.candidate_id]=role
        positions[c.candidate_id]=key
        if key not in groups or priority>groups[key][1]:groups[key]=(c,priority)
    counts=dict(content=0,evidence=0,cover=0)
    limits=dict(content=content_limit,evidence=evidence_limit,cover=cover_limit)
    selected=[];omitted=[];missing=[];selected_groups=set()
    expected_counts=dict(content=0,evidence=0,cover=0)
    for key,(candidate,_) in groups.items():
        role=roles[candidate.candidate_id]
        expected_counts[role]+=1
        if counts[role]>=limits[role]:
            omitted.append(candidate.candidate_id);missing.append(role+'_asset_limit');continue
        counts[role]+=1;selected.append(candidate);selected_groups.add(key)
    # Preserve repeated positions even where a byte-identical asset is saved once.
    positions={cid:groups[key][0].candidate_id for cid,key in positions.items() if key in selected_groups}
    return dict(selected=tuple(selected),omitted=omitted,missing_reasons=list(dict.fromkeys(missing)),
                roles=roles,positions=positions,logical_counts=counts,expected_counts=expected_counts)


def validate_completeness(value,snapshot_sha256):
    if (type(value) is not dict or type(value.get('requested_scope')) is not str
            or not 0<len(value['requested_scope'])<=128
            or value.get('source_snapshot_sha256')!=snapshot_sha256
            or snapshot_sha256 is not None and (type(snapshot_sha256) is not str
                or not re.fullmatch('[0-9a-f]{64}',snapshot_sha256))
            or type(value.get('required')) not in (list,tuple) or not value['required']
            or not set(value['required'])<=set(DIMENSIONS)
            or type(value.get('missing_reasons')) not in (list,tuple)
            or any(type(s) is not str or not re.fullmatch('[a-zA-Z0-9_:-]{1,128}',s) for s in value['missing_reasons'])):
        raise ValueError('completeness_contract_invalid')
    for name in DIMENSIONS:
        dimension=value.get(name)
        if type(dimension) is not dict or set(dimension)!={'status','expected','observed'} or dimension['status'] not in STATES:
            raise ValueError('completeness_dimension_invalid')
        for count in (dimension['expected'],dimension['observed']):
            if count is not None and (type(count) is not int or not 0<=count<=1000000):
                raise ValueError('completeness_count_invalid')
    return {key:value[key] for key in ('requested_scope','required',*DIMENSIONS,'source_snapshot_sha256','missing_reasons')}


def unknown_completeness(resolution,files,plan):
    originals=[f for f in files if not f.get('representation')]
    media=[f for f in originals if f.get('asset_role')=='content' and f['mime'].split('/')[0] in ('image','video','audio')]
    required=['media'] if resolution.kind in ('image','video','audio') else ['text']
    # A video page/poster-only result has no target media, even if the files exist.
    target=[f for f in media if resolution.kind!='video' or f['mime'].startswith('video/')]
    return dict(requested_scope='single_public_link',required=required,
        text=dict(status='unknown',expected=None,observed=None),
        media=dict(status='unknown' if target else 'partial' if required==['media'] else 'unknown',
                   expected=None,observed=len(target) if required==['media'] else None),
        attachments=dict(status='unknown',expected=None,observed=None),
        source_snapshot_sha256=next((f['sha256'] for f in originals if f.get('asset_role')=='evidence'),
                                    originals[0]['sha256'] if originals else None),
        missing_reasons=plan['missing_reasons']+['content_completeness_unverified'])


def required_complete(value):
    return all(value[name]['status']=='complete' for name in value['required'])
