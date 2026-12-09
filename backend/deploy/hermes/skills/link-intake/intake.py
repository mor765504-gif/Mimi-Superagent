"""Thin Hermes Skill wrapper over existing link_intake_create & LinkIntakeService.

This module MUST NOT duplicate platform parsers, bypass SecureFetcher/Core
adoption boundaries, coerce original-only downloads into derived conversion
success, or auto-send to external channels without explicit user confirmation.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Any, Callable, Iterable, Mapping

from adapters.link_intake.service import LinkIntakeService, OUTPUTS
from adapters.share_intake import mcp_server
from deploy.mimi_cli.mimi_skill_features import (
    check_skill_external_action_guard,
    parse_skill_frontmatter,
)

SUPPORTED_PLATFORMS: tuple[str, ...] = (
    'bilibili',
    'douyin',
    'youtube',
    'x',
    'reddit',
    'xiaohongshu',
    'instagram',
    'tiktok',
    'wechat',
    'chatgpt',
    'claude',
    'gemini',
)

PLATFORM_PROVIDERS: dict[str, tuple[str, ...]] = {
    'bilibili': ('adapters.link_intake.providers.bilibili.BilibiliProvider',),
    'douyin': ('adapters.link_intake.providers.douyin.DouyinProvider',),
    'youtube': ('adapters.link_intake.providers.youtube.YouTubeProvider',),
    'x': ('adapters.link_intake.providers.x.XProvider',),
    'reddit': ('adapters.link_intake.providers.reddit.RedditProvider',),
    'xiaohongshu': ('adapters.link_intake.providers.xiaohongshu.XiaohongshuProvider',),
    'instagram': ('adapters.link_intake.providers.instagram.InstagramProvider',),
    'tiktok': ('adapters.link_intake.providers.tiktok.TikTokProvider',),
    'wechat': ('adapters.link_intake.providers.wechat.WeChatProvider',),
    'chatgpt': ('adapters.link_intake.providers.chatgpt.ChatGPTProvider',),
    'claude': (
        'adapters.link_intake.providers.claude.ClaudeProvider',
        'adapters.link_intake.providers.claude_artifact.ClaudePublishedArtifactProvider',
    ),
    'gemini': ('adapters.link_intake.providers.gemini.GeminiProvider',),
}

_SKILL_MD_PATH = Path(__file__).with_name('SKILL.md')


def load_skill_meta() -> dict[str, Any]:
    """Load Tier-1 frontmatter metadata from SKILL.md."""
    if _SKILL_MD_PATH.is_file():
        return parse_skill_frontmatter(_SKILL_MD_PATH.read_text(encoding='utf-8'))
    return {
        'name': 'link-intake',
        'description': '',
        'triggers': list(SUPPORTED_PLATFORMS),
        'safety_flags': ['no_default_external_send', 'explicit_external_action_required'],
    }


SKILL_META: dict[str, Any] = load_skill_meta()


def guard_external_action(
    action: str | None,
    *,
    user_confirmed: bool = False,
    skill_meta: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Enforce check_skill_external_action_guard on any external send/publish flag."""
    if not action:
        return None
    meta = skill_meta if skill_meta is not None else SKILL_META
    return check_skill_external_action_guard(meta, action, user_confirmed=user_confirmed)


def _validate_requested_outputs(requested_outputs: Iterable[str] | None) -> tuple[str, ...]:
    if not requested_outputs:
        return ()
    out: list[str] = []
    for item in requested_outputs:
        if not isinstance(item, str) or item not in OUTPUTS:
            raise ValueError(f'unsupported_requested_output:{item}')
        if item not in out:
            out.append(item)
    return tuple(out)


def _is_derived_file(file_entry: Mapping[str, Any]) -> bool:
    if file_entry.get('derived') is True:
        return True
    rep = file_entry.get('representation')
    return isinstance(rep, str) and rep.startswith('derived_')


def _extract_mcp_payload(response: Mapping[str, Any]) -> tuple[dict[str, Any], bool]:
    """Decode MCP tools/call result or direct dict from a custom mcp_caller."""
    if 'result' in response and isinstance(response['result'], Mapping):
        inner = response['result']
    else:
        inner = response
    if 'content' in inner and isinstance(inner['content'], list):
        is_error = bool(inner.get('isError'))
        text_parts = [
            item.get('text', '')
            for item in inner['content']
            if isinstance(item, Mapping) and item.get('type') == 'text'
        ]
        raw_text = '\n'.join(p for p in text_parts if p)
        if not raw_text:
            return {'status': 'failed', 'reason': 'empty_mcp_response', 'files': []}, True
        parsed = json.loads(raw_text)
        if not isinstance(parsed, dict):
            return {'status': 'failed', 'reason': 'invalid_mcp_payload', 'files': []}, True
        return parsed, is_error
    return dict(inner), bool(inner.get('isError'))


def _summarize_mcp_result(
    payload: Mapping[str, Any],
    *,
    requested_outputs: tuple[str, ...],
    is_error: bool = False,
) -> dict[str, Any]:
    files = [dict(f) for f in payload.get('files', ()) if isinstance(f, Mapping)]
    phases = [dict(p) for p in payload.get('phases', ()) if isinstance(p, Mapping)]
    originals = [f for f in files if not _is_derived_file(f)]
    derived_files = [f for f in files if _is_derived_file(f)]

    signed_downloads = [
        {
            'filename': f.get('filename'),
            'mime': f.get('mime'),
            'size_bytes': f.get('size_bytes'),
            'download_url': f.get('download_url'),
            'download_expires_at': f.get('download_expires_at'),
            'snapshot_id': f.get('snapshot_id'),
        }
        for f in files
        if f.get('download_url')
    ]

    persistent_refs: list[dict[str, Any]] = []
    for f in files:
        ref_entry: dict[str, Any] = {}
        if f.get('snapshot_id'):
            ref_entry['snapshot_id'] = f['snapshot_id']
        if f.get('material_ref'):
            ref_entry['material_ref'] = f['material_ref']
        if f.get('opaque_ref'):
            ref_entry['opaque_ref'] = f['opaque_ref']
        if ref_entry:
            persistent_refs.append(ref_entry)

    derive_phases = [p for p in phases if p.get('phase') == 'derive']
    # Original acquisition NEVER counts as derived conversion success.
    if not requested_outputs:
        derived_success = False
    elif derive_phases:
        derived_success = (
            all(p.get('status') == 'ok' for p in derive_phases)
            and bool(derived_files)
        )
    else:
        derived_success = False

    completeness = payload.get('completeness') if isinstance(payload.get('completeness'), Mapping) else None
    coverage_gaps: list[str] = []
    if completeness:
        for reason in completeness.get('missing_reasons') or ():
            if isinstance(reason, str) and reason not in coverage_gaps:
                coverage_gaps.append(reason)
        for omitted in completeness.get('omitted_candidates') or ():
            gap = f'omitted:{omitted}'
            if gap not in coverage_gaps:
                coverage_gaps.append(gap)
    for p in derive_phases:
        if p.get('status') != 'ok' and isinstance(p.get('reason'), str):
            if p['reason'] not in coverage_gaps:
                coverage_gaps.append(p['reason'])

    status = payload.get('status') or ('failed' if is_error else 'unknown')
    return {
        'status': status,
        'reason': payload.get('reason'),
        'source': payload.get('source'),
        'message': payload.get('message'),
        'cards_delivered': bool(payload.get('cards_delivered', False)),
        'originals': originals,
        'derived_files': derived_files,
        'derived_success': derived_success,
        'requested_outputs': list(requested_outputs),
        'signed_downloads': signed_downloads,
        'persistent_refs': persistent_refs,
        'coverage_gaps': coverage_gaps,
        'completeness': dict(completeness) if completeness is not None else None,
        'phases': phases,
    }


def intake_via_mcp(
    text: str,
    *,
    requested_outputs: Iterable[str] = (),
    mcp_caller: Callable[[str, dict[str, Any]], Mapping[str, Any]] | None = None,
    client: Any = None,
    channel: str = 'link',
    external_action: str | None = None,
    user_confirmed: bool = False,
) -> dict[str, Any]:
    """Route link intake through existing link_intake_create MCP tool."""
    blocked = guard_external_action(external_action, user_confirmed=user_confirmed)
    if blocked is not None:
        return {
            'status': 'blocked',
            'reason': blocked['reason'],
            'message': blocked['message'],
            'blocked': blocked,
            'originals': [],
            'derived_files': [],
            'derived_success': False,
            'signed_downloads': [],
            'persistent_refs': [],
            'coverage_gaps': [blocked['reason']],
            'phases': [],
            'cards_delivered': False,
        }

    if not isinstance(text, str) or not text.strip() or len(text) > 16384:
        raise ValueError('invalid_link_text')
    outputs = _validate_requested_outputs(requested_outputs)
    args: dict[str, Any] = {'text': text}
    if outputs:
        args['requested_outputs'] = list(outputs)

    if mcp_caller is not None:
        raw_response = mcp_caller('link_intake_create', args)
    elif client is not None:
        raw_response = mcp_server.handle_message(
            {
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'tools/call',
                'params': {'name': 'link_intake_create', 'arguments': args},
            },
            client,
            channel=channel,
        )
    else:
        raise ValueError('mcp_caller_or_client_required')

    payload, is_error = _extract_mcp_payload(raw_response)
    return _summarize_mcp_result(payload, requested_outputs=outputs, is_error=is_error)


def intake_via_service(
    url: str,
    *,
    service: LinkIntakeService,
    candidate_ids: Iterable[str] | None = None,
    requested_outputs: Iterable[str] = (),
    adopt: bool = True,
    external_action: str | None = None,
    user_confirmed: bool = False,
) -> dict[str, Any]:
    """Route link intake through an existing LinkIntakeService instance."""
    blocked = guard_external_action(external_action, user_confirmed=user_confirmed)
    if blocked is not None:
        return {
            'status': 'blocked',
            'reason': blocked['reason'],
            'message': blocked['message'],
            'blocked': blocked,
            'originals': [],
            'derived_files': [],
            'derived_success': False,
            'signed_downloads': [],
            'persistent_refs': [],
            'coverage_gaps': [blocked['reason']],
            'phases': [],
            'cards_delivered': False,
        }

    if not isinstance(service, LinkIntakeService):
        raise ValueError('link_intake_service_required')
    outputs = _validate_requested_outputs(requested_outputs)

    phases: list[dict[str, Any]] = []
    resolved = service.resolve(url)
    phases.append(resolved.to_dict())
    if resolved.status != 'ok':
        return {
            'status': resolved.status,
            'reason': resolved.reason,
            'source': None,
            'originals': [],
            'derived_files': [],
            'derived_success': False,
            'requested_outputs': list(outputs),
            'signed_downloads': [],
            'persistent_refs': [],
            'coverage_gaps': [resolved.reason] if resolved.reason else [],
            'phases': phases,
            'cards_delivered': False,
        }

    resolution = resolved.result
    selected_ids = (
        tuple(candidate_ids)
        if candidate_ids is not None
        else (resolution.candidates[0].candidate_id,)
    )
    candidates_by_id = {c.candidate_id: c for c in resolution.candidates}

    fetch_receipts = service.fetch(resolution, list(selected_ids))
    originals: list[dict[str, Any]] = []
    derived_files: list[dict[str, Any]] = []
    persistent_refs: list[dict[str, Any]] = []
    coverage_gaps: list[str] = []
    derive_receipts: list[dict[str, Any]] = []
    cancelled = False

    for cid, fetched in zip(selected_ids, fetch_receipts):
        phases.append(fetched.to_dict())
        if fetched.reason == 'request_cancelled':
            cancelled = True
            if 'request_cancelled' not in coverage_gaps:
                coverage_gaps.append('request_cancelled')
            break
        if fetched.status != 'ok':
            if fetched.reason and fetched.reason not in coverage_gaps:
                coverage_gaps.append(fetched.reason)
            continue

        candidate = candidates_by_id.get(cid)
        orig_entry: dict[str, Any] = {
            'candidate_id': cid,
            'staged_token': fetched.result,
            'mime': candidate.mime if candidate else None,
            'kind': candidate.kind if candidate else None,
            'filename': candidate.original_name if candidate else None,
            'derived': False,
        }

        if not adopt:
            originals.append(orig_entry)
            continue

        adopted = service.adopt(fetched.result)
        phases.append(adopted.to_dict())
        if adopted.status != 'ok':
            if adopted.reason and adopted.reason not in coverage_gaps:
                coverage_gaps.append(adopted.reason)
            if adopted.status == 'unknown':
                # Never coerce unknown adoption into success or retry it.
                originals.append({**orig_entry, 'adoption_status': 'unknown'})
            continue

        orig_entry['opaque_ref'] = adopted.result
        orig_entry['material_ref'] = adopted.original.to_dict() if adopted.original else None
        originals.append(orig_entry)
        persistent_refs.append({
            'opaque_ref': adopted.result,
            'material_ref': orig_entry['material_ref'],
        })

        if outputs:
            derived = service.derive(adopted.result, outputs)
            d_dict = derived.to_dict()
            phases.append(d_dict)
            derive_receipts.append(d_dict)
            if derived.status == 'ok':
                derived_files.append({
                    'derived': True,
                    'derived_from': orig_entry['material_ref'],
                    'outputs': list(outputs),
                    'receipt': d_dict,
                })
            elif derived.reason and derived.reason not in coverage_gaps:
                coverage_gaps.append(derived.reason)

    # Original-only acquisition NEVER counts as derived conversion success.
    if not outputs:
        derived_success = False
    elif derive_receipts:
        derived_success = all(r.get('status') == 'ok' for r in derive_receipts) and bool(derived_files)
    else:
        derived_success = False

    if cancelled:
        status = 'unavailable'
        reason = 'request_cancelled'
    elif any(p.get('phase') == 'adopt' and p.get('status') == 'unknown' for p in phases):
        status = 'unknown'
        reason = next(
            (p.get('reason') for p in phases if p.get('phase') == 'adopt' and p.get('status') == 'unknown'),
            'adoption_unknown_no_resend',
        )
    elif persistent_refs and (not outputs or derived_success) and not coverage_gaps:
        status = 'ok'
        reason = None
    elif originals or persistent_refs:
        status = 'partial'
        reason = coverage_gaps[0] if coverage_gaps else None
    else:
        status = next(
            (p.get('status') for p in reversed(phases) if p.get('status') != 'ok'),
            'failed',
        )
        reason = coverage_gaps[0] if coverage_gaps else None

    return {
        'status': status,
        'reason': reason,
        'source': resolution.source,
        'originals': originals,
        'derived_files': derived_files,
        'derived_success': derived_success,
        'requested_outputs': list(outputs),
        'signed_downloads': [],
        'persistent_refs': persistent_refs,
        'coverage_gaps': coverage_gaps,
        'phases': phases,
        'cards_delivered': False,
    }


def run_link_intake(
    text_or_url: str,
    *,
    requested_outputs: Iterable[str] = (),
    mcp_caller: Callable[[str, dict[str, Any]], Mapping[str, Any]] | None = None,
    client: Any = None,
    service: LinkIntakeService | None = None,
    candidate_ids: Iterable[str] | None = None,
    channel: str = 'link',
    external_action: str | None = None,
    user_confirmed: bool = False,
) -> dict[str, Any]:
    """Unified wrapper dispatching to MCP (link_intake_create) or LinkIntakeService."""
    if mcp_caller is not None or client is not None:
        return intake_via_mcp(
            text_or_url,
            requested_outputs=requested_outputs,
            mcp_caller=mcp_caller,
            client=client,
            channel=channel,
            external_action=external_action,
            user_confirmed=user_confirmed,
        )
    if service is not None:
        return intake_via_service(
            text_or_url,
            service=service,
            candidate_ids=candidate_ids,
            requested_outputs=requested_outputs,
            external_action=external_action,
            user_confirmed=user_confirmed,
        )
    raise ValueError('mcp_or_service_required')


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Hermes link-intake Skill CLI wrapper')
    parser.add_argument('target', nargs='?', help='URL or share text to intake')
    parser.add_argument('--text', dest='text', help='URL or Chinese share prose')
    parser.add_argument(
        '--output',
        dest='outputs',
        action='append',
        default=[],
        help='Optional requested derived output (e.g. document)',
    )
    parser.add_argument('--socket', default=os.environ.get('SHARE_INTAKE_SOCKET'), help='Core share-intake socket path')
    parser.add_argument('--channel', default=os.environ.get('SHARE_INTAKE_CHANNEL') or 'link', help='Hermes profile window (link|secretary)')
    parser.add_argument('--external-action', default=None, help='Optional external send/publish action flag')
    parser.add_argument('--confirm-external-action', action='store_true', help='Explicit user confirmation for external action')
    parser.add_argument('--list-platforms', action='store_true', help='List the 12 supported platforms and exit')
    args = parser.parse_args(argv)

    if args.list_platforms:
        print(json.dumps({'platforms': list(SUPPORTED_PLATFORMS), 'providers': PLATFORM_PROVIDERS}, ensure_ascii=False, indent=2))
        return 0

    text = args.text if args.text is not None else args.target
    if not text:
        parser.error('target or --text is required unless --list-platforms is set')

    blocked = guard_external_action(args.external_action, user_confirmed=args.confirm_external_action)
    if blocked is not None:
        print(json.dumps({'status': 'blocked', 'reason': blocked['reason'], 'message': blocked['message']}, ensure_ascii=False))
        return 1

    if not args.socket:
        print(json.dumps({'status': 'unavailable', 'reason': 'share_intake_socket_required', 'message': 'SHARE_INTAKE_SOCKET or --socket is required for live MCP intake.'}, ensure_ascii=False))
        return 1

    from assisthub_core.core_protocol import CoreClient

    client = CoreClient(args.socket, timeout=mcp_server.CREATE_TIMEOUT_S)
    result = intake_via_mcp(
        text,
        requested_outputs=args.outputs,
        client=client,
        channel=args.channel,
        external_action=args.external_action,
        user_confirmed=args.confirm_external_action,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get('status') in ('ok', 'partial') else 1


if __name__ == '__main__':
    raise SystemExit(main())
