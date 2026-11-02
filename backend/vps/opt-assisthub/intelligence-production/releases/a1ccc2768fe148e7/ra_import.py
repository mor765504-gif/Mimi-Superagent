"""Offline, deterministic RA handoff normalization. Never fetches or writes a DB.

Database consumers must upsert opportunities by id and sources by id, and must
not overwrite existing personal selection/contact state with import defaults.
Run: python ra_import.py PACKAGE.zip --output normalized.json --as-of YYYY-MM-DD
"""
import argparse
from collections import Counter
from copy import deepcopy
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit
from uuid import UUID, uuid5
from zipfile import ZipFile

NAMESPACE = UUID('4e0ac01c-0bbd-5307-a7c8-4cef3bd74688')
BUCKETS = {'priority_now', 'second_batch', 'verify_first', 'defer', 'source_only'}


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def stable_id(kind, key):
    return str(uuid5(NAMESPACE, kind + ':' + key))


def exact_date(value):
    if isinstance(value, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError:
            pass
    return None


def normalize(seed, registry, as_of=None):
    if seed.get('schema_version') != 'ra-handoff-seed-v1' or registry.get('schema_version') != 'ra-source-seed-v1':
        raise ValueError('unsupported_seed_schema')
    baseline = date.fromisoformat(seed['as_of']).isoformat()
    comparison_date = date.fromisoformat(as_of or baseline).isoformat()
    opportunities, sources = [], []
    seen_ids, seen_urls, seen_source_ids = set(), set(), set()
    for source in registry['sources']:
        url, old_id = source['url'], source['source_seed_id']
        parsed = urlsplit(url)
        if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError('invalid_source_url')
        if url in seen_urls or old_id in seen_source_ids:
            raise ValueError('duplicate_source_identity')
        seen_urls.add(url)
        seen_source_ids.add(old_id)
        sources.append({'id': stable_id('source', url), 'source_seed_id': old_id,
            'canonical_url': url, 'original_url': url, 'allowed_host': parsed.hostname,
            'university': deepcopy(source.get('universities', [])),
            'source_kind': deepcopy(source.get('source_kinds', [])),
            'school_official_domain_claim': source.get('school_official_domain'),
            'enabled': False, 'access_status': 'unverified_seed', 'last_success_at': None,
            'provenance_level': 'workbook_import', 'baseline_as_of': registry['as_of'],
            'content_hash': digest(source), 'raw': deepcopy(source)})
    for record in seed['records']:
        legacy_id = record['legacy_id']
        if not isinstance(legacy_id, str) or not re.fullmatch(r'HKRA-\d{3}', legacy_id) or legacy_id in seen_ids:
            raise ValueError('invalid_or_duplicate_legacy_id')
        seen_ids.add(legacy_id)
        fields = record['legacy_original_fields']
        assessment = record['current_workbook_assessment']
        bucket = record['action_bucket']
        if bucket not in BUCKETS:
            raise ValueError('invalid_action_bucket')
        deadline_raw = fields.get('申请截止')
        deadline = exact_date(deadline_raw)
        expired = bool(deadline and deadline < comparison_date)
        nature = fields.get('记录性质', '')
        kind = ('historical' if '历史' in nature else 'portal' if bucket == 'source_only'
                else 'project_lead' if '研究项目参考' in nature else 'vacancy' if nature == '具体岗位' else 'unknown')
        reviews = [deepcopy(r) for r in seed.get('review_notes', []) if legacy_id in str(r.get('编号／范围', ''))]
        # A corrected aggregate page remains an imported record, never a new vacancy.
        if any('汇总' in str(r.get('核验结果', '')) for r in reviews):
            kind = 'portal'
        links = [s['id'] for s in sources if any(str(ref).startswith(legacy_id + ':') for ref in s['raw'].get('references', []))]
        opportunities.append({'id': stable_id('opportunity', legacy_id), 'legacy_id': legacy_id,
            'university': fields.get('学校'), 'title': assessment.get('机会') or fields.get('项目/岗位名字'),
            'opportunity_type': kind, 'canonical_url': fields.get('官方URL'),
            'original_urls': {k: deepcopy(fields.get(k)) for k in ('官方URL', '备用URL')}, 'source_ids': links,
            'provenance_level': 'workbook_import', 'verification_status': 'needs_refetch',
            'source_checked_at': assessment.get('资料核验日'), 'legacy_checked_at': fields.get('核验日期'),
            'source_published_at_raw': fields.get('发布日期'), 'source_deadline_raw': deadline_raw,
            'source_deadline': deadline, 'deadline_precision': 'date' if deadline else 'unparsed',
            'source_timezone': 'Asia/Hong_Kong', 'deadline_comparison_as_of': comparison_date,
            'recruitment_status': 'deadline_passed' if expired else 'unknown',
            'is_new_opportunity': False, 'current_application_verified': False,
            'baseline_as_of': baseline, 'assessment_as_of': record.get('assessment_as_of'),
            'imported_action_bucket': bucket, 'action_bucket': 'defer' if expired else bucket,
            'direct_eligibility': 'not_applicable' if kind in ('portal', 'historical') else 'needs_confirmation',
            'project_status': 'unknown', 'student_appointment_status': 'unknown',
            'selected': False, 'personal_state_defaults': {'selected': False, 'contact_state': 'unrecorded', 'suggested_followup_at': None},
            'imported_assessment': deepcopy(assessment), 'imported_followup': deepcopy(record.get('followup_record')),
            'review_notes': reviews, 'content_hash': digest({'record': record, 'review_notes': reviews}),
            'raw': deepcopy(record)})
    opportunities.sort(key=lambda r: r['legacy_id'])
    sources.sort(key=lambda r: r['id'])
    stats = {'records': len(opportunities), 'sources': len(sources),
        'imported_action_buckets': dict(sorted(Counter(r['imported_action_bucket'] for r in opportunities).items())),
        'opportunity_types': dict(sorted(Counter(r['opportunity_type'] for r in opportunities).items())),
        'past_explicit_deadlines': sum(r['recruitment_status'] == 'deadline_passed' for r in opportunities),
        'selected': 0, 'verified_current_applications': 0, 'fetched_sources': 0,
        'needs_refetch': len(opportunities)}
    return {'schema_version': 'assisthub-ra-normalized-v1', 'baseline_as_of': baseline,
        'comparison_as_of': comparison_date, 'source_content_hash': digest({'seed': seed, 'registry': registry}),
        'import_policy': {'mode': 'offline_baseline', 'personal_state': 'insert_defaults_only_never_overwrite',
                          'opportunity_upsert_key': 'id', 'source_upsert_key': 'id', 'creates_personal_tasks': False},
        'seed_metadata': deepcopy({k: v for k, v in seed.items() if k != 'records'}),
        'registry_metadata': deepcopy({k: v for k, v in registry.items() if k != 'sources'}),
        'opportunities': opportunities, 'sources': sources, 'statistics': stats}


def load_package(path, as_of=None):
    with ZipFile(path) as archive:
        manifest = json.loads(archive.read('MANIFEST.sha256.json'))
        if manifest.get('schema_version') != 'ra-handoff-manifest-v1':
            raise ValueError('unsupported_manifest_schema')
        declared = {entry['path']: entry for entry in manifest['files']}
        for name, entry in declared.items():
            payload = archive.read(name)
            if len(payload) != entry['bytes'] or hashlib.sha256(payload).hexdigest() != entry['sha256']:
                raise ValueError('manifest_mismatch:' + name)
        required = ('ra_seed_v1.json', 'ra_source_registry_seed.json')
        if any(name not in declared for name in required):
            raise ValueError('seed_not_manifested')
        result = normalize(*(json.loads(archive.read(name)) for name in required), as_of=as_of)
        if result['statistics']['records'] != manifest['counts']['total'] or result['statistics']['sources'] != manifest['source_registry_urls']:
            raise ValueError('manifest_count_mismatch')
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('package')
    parser.add_argument('--output', required=True)
    parser.add_argument('--as-of', help='Date for deadline comparison; defaults to baseline, never refreshes evidence dates')
    args = parser.parse_args()
    result = load_package(args.package, args.as_of)
    # Output includes personal workbook data; create privately before writing.
    fd = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, 'w') as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
        stream.write('\n')
    print(json.dumps(result['statistics'], ensure_ascii=False))


if __name__ == '__main__':
    main()
