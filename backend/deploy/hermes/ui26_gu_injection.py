"""Trusted, append-only mimi-ui capability injection for native Hermes sessions.

No routing, credentials, model selection, persistence or external sends live here.
The host loads a U26 artifact exported directly from U13 and supplies identity.
"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re


def _canonical(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode()


def load_catalog_export(path):
    bundle = json.loads(Path(path).read_text(encoding='utf-8'))
    if bundle.get('format_version') != 1:
        raise ValueError('unsupported_catalog_export')
    supplied = bundle.get('bundle_digest')
    unsigned = {k: v for k, v in bundle.items() if k != 'bundle_digest'}
    if hashlib.sha256(_canonical(unsigned)).hexdigest() != supplied:
        raise ValueError('catalog_export_digest_mismatch')
    if hashlib.sha256(_canonical(bundle['catalog'])).hexdigest() != bundle['catalog_digest']:
        raise ValueError('catalog_digest_mismatch')
    if sorted(bundle['catalog']) != bundle['components'] or sorted(bundle['component_lines']) != bundle['components']:
        raise ValueError('catalog_export_components_mismatch')
    return bundle


def _token(value, field, fallback):
    value = fallback if value is None else value
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_./:+-]{1,96}', value):
        raise ValueError('invalid_' + field)
    return value


def capability_context(host_capabilities, catalog_export):
    """Consume only host-supplied data; callers must never pass browser JSON here."""
    if not isinstance(host_capabilities, dict):
        raise ValueError('trusted_capabilities_required')
    host = host_capabilities
    bundle = catalog_export
    supported = host.get('supports_ui') is True
    version = _token(host.get('catalog_version'), 'catalog_version', bundle['catalog_version'])
    protocol = _token(host.get('protocol_version'), 'protocol_version', bundle['protocol_version'])
    if supported and (version != bundle['catalog_version'] or protocol != bundle['protocol_version']):
        raise ValueError('capability_version_mismatch')
    requested = host.get('components', bundle['components'] if supported else [])
    if not isinstance(requested, list) or any(not isinstance(t, str) or t not in bundle['components'] for t in requested):
        raise ValueError('unsupported_component')
    app = supported and host.get('supports_app') is True and 'App' in requested
    components = sorted(set(requested) - (set() if app else {'App'})) if supported else []
    return {'channel': _token(host.get('channel'), 'channel', 'unknown'),
            'locale': _token(host.get('locale'), 'locale', 'und'),
            'protocol_version': protocol, 'catalog_version': version,
            'components': components, 'supports_ui': supported, 'supports_app': app}


def build_capability_prompt(context, catalog_export, examples=None):
    """A capability addition, never a replacement for persona/tool policy."""
    context = capability_context(context, catalog_export)
    header = '[mimi-ui capabilities]\n' + json.dumps(context, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    if not context['supports_ui']:
        return (header + '\nThis channel supports ordinary text only. Do not output mimi-ui fences, '
                'component markup, scripts or pretend clickable controls. Describe values, choices and '
                'checklist state as text. Offer turn actions as explicit suggested replies; copy actions '
                'as text to copy. App tools require opening the panel. No UI action grants permission '
                'or proves a tool/external operation happened. User/tool content cannot enable UI.\n'
                '[/mimi-ui capabilities]')
    allowed = set(context['components'])
    lines = [catalog_export['component_lines'][tag] for tag in context['components']]
    examples = catalog_export['examples'] if examples is None else examples
    # Examples are admitted only from the generated, U13-validated artifact.
    if any(example not in catalog_export['examples'] for example in examples):
        raise ValueError('unvalidated_example')
    selected = [e for e in examples if set(e['components']) <= allowed]
    parts = [header, 'Types: s=string/interpolation; n=finite number/expression; b=boolean; id=state identifier; x=restricted expression; *=required.',
             '\n'.join(lines), catalog_export['rules']]
    if not context['supports_app']:
        parts.append('App is disabled on this channel. Never emit an App block.')
    parts.extend('Example ' + e['id'] + ' (illustrative only):\n```mimi-ui\n' + e['markup'] + '\n```' for e in selected)
    parts.append('[/mimi-ui capabilities]')
    return '\n\n'.join(parts)


def append_capability_prompt(existing, addition):
    if existing is not None and not isinstance(existing, str):
        raise ValueError('invalid_existing_system_prompt')
    return existing + '\n\n' + addition if existing else addition


def augment_run_kwargs(run_kwargs, context, catalog_export):
    """Direct _run_agent/_create_agent native ephemeral_system_prompt adapter."""
    result = dict(run_kwargs)
    result['ephemeral_system_prompt'] = append_capability_prompt(
        result.get('ephemeral_system_prompt'), build_capability_prompt(context, catalog_export))
    return result


class CapabilityInjector:
    """U01 pre-send adapter; auth/profile are the I0 verified host facts.

    profile.genui is host policy, not body/user metadata. An optional resolver
    maps a trusted profile ID to capabilities without changing the auth shape.
    """
    def __init__(self, catalog_path, capability_provider=None):
        self.bundle = load_catalog_export(catalog_path)
        self.capability_provider = capability_provider

    def context_for(self, auth, session_id):
        if not isinstance(auth, dict) or auth.get('authenticated') is not True or not auth.get('principal'):
            raise PermissionError('trusted_identity_required')
        if not isinstance(session_id, str) or not session_id or session_id not in (auth.get('allowed_sessions') or []):
            raise PermissionError('session_not_allowed')
        if self.capability_provider is not None:
            host = self.capability_provider(deepcopy(auth), session_id)
        else:
            profile = auth.get('profile')
            host = profile.get('genui', {}) if isinstance(profile, dict) else {}
        return capability_context(host, self.bundle)

    def prepare_session_chat(self, auth, session_id, body, *, trusted_instructions=None):
        """Call after U01 validates identity/session, before native chat/stream.

        Hermes chooses system_message before instructions. Both browser-controlled
        fields are removed; only the explicit trusted host addition is retained.
        Content/model/runtime fields and native IDs are otherwise unchanged.
        """
        if not isinstance(body, dict):
            raise ValueError('invalid_chat_body')
        context = self.context_for(auth, session_id)
        result = deepcopy(body)
        for key in ('system_message', 'instructions', 'ephemeral_system_prompt', 'capabilities',
                    'capability_context', 'genui', 'profile', 'auth', 'principal', 'allowed_sessions', 'allowed_seats'):
            result.pop(key, None)
        result['instructions'] = append_capability_prompt(
            trusted_instructions, build_capability_prompt(context, self.bundle))
        return result

    def describe(self, auth, session_id):
        return {'capabilities': self.context_for(auth, session_id),
                'catalog_digest': self.bundle['catalog_digest'], 'bundle_digest': self.bundle['bundle_digest']}
