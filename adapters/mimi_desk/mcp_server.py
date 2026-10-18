"""Newline JSON-RPC MCP server; host hook supplies per-call origin, never env.

Private `_desk_session` / `_school_turn` fields are installed by the ingress
hook and intentionally absent from discovery. The MCP transport and hook share
the gateway UID trust boundary, like the existing school ingress. This is not
a sandbox against arbitrary code running as that UID.
"""
import argparse
import hashlib
import json
import math
import sys

from .client import ApiClient, DeskError

PROFILES = {'ask_ai_daily': 'ai-daily', 'ask_frugal': 'frugal',
            'ask_link_intake': 'link-intake', 'ask_maint': 'maint', 'ask_school': 'school'}
TOOL_NAMES = tuple(PROFILES)
SESSION_FIELDS = {'chat_type', 'chat_id', 'session_id', 'user_id', 'message_id', 'profile', 'platform'}


def failure(status, code, **details):
    return {'status': status, 'data': None, 'error': {'code': code, **details}}


def clean_arguments(args):
    if (not isinstance(args, dict) or set(args) - {'task', 'context'} or
            not isinstance(args.get('task'), str) or not 0 < len(args['task'].strip()) <= 24000 or
            ('context' in args and (not isinstance(args['context'], str) or len(args['context']) > 8000))):
        raise ValueError('invalid_arguments')
    return dict(args)


def school_arguments(args):
    # The existing broker has no general chat operation. Never turn arbitrary
    # prose into enrollment, study, management, approval or write commands.
    query = args['task']
    if args.get('context'):
        query += '\n\nContext:\n' + args['context']
    if len(query) > 2000:
        raise ValueError('school_query_too_long')
    return {'query': query}


def validate_session(source):
    if isinstance(source, dict) and source.get('chat_type') == 'group':
        raise ValueError('group_forbidden')
    if (not isinstance(source, dict) or set(source) != SESSION_FIELDS or
            any(not isinstance(v, str) or not v or len(v) > 512 for v in source.values()) or
            source['chat_type'] != 'dm' or source['profile'] != 'default' or source['platform'] != 'wecom'):
        raise ValueError('trusted_session_required')
    return dict(source)


class Desk:
    def __init__(self, config):
        if not isinstance(config, dict):
            raise ValueError('configuration_error')
        self.config = config

    def call_tool(self, name, args):
        try:
            if name not in PROFILES or not isinstance(args, dict):
                raise ValueError('invalid_arguments')
            source = validate_session(args.get('_desk_session'))
            clean = dict(args)
            clean.pop('_desk_session', None)
            credential = clean.pop('_school_turn', None)
            clean = clean_arguments(clean)
            timeout = self.config.get('timeout', 180)
            if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 300:
                raise DeskError('configuration_error', 'unavailable')
            profile = PROFILES[name]
            if profile == 'school':
                return self._school(clean, source, credential, timeout)
            listener = self.config.get('listener')
            profile_config = self.config.get('profiles', {}).get(profile)
            if not isinstance(listener, dict) or not isinstance(profile_config, dict):
                raise DeskError('configuration_error', 'unavailable')
            endpoint = dict(listener)
            endpoint['key_file'] = profile_config.get('key_file')
            text = ApiClient(endpoint, profile=profile, timeout=timeout).ask(clean, source)
            return {'status': 'ok', 'data': {'text': text}, 'error': None}
        except DeskError as exc:
            return failure(exc.status, exc.code, **exc.details)
        except (ValueError, TypeError, KeyError):
            return failure('refused', 'group_forbidden' if isinstance(args, dict) and
                           isinstance(args.get('_desk_session'), dict) and
                           args['_desk_session'].get('chat_type') == 'group' else 'invalid_arguments_or_source')

    def _school(self, args, source, credential, timeout):
        from adapters.secretary_school.turn_auth import canonical
        query = school_arguments(args)
        # Early binding check only. The existing broker performs authoritative
        # signature/expiry/replay verification, with no new key or signer here.
        try:
            claims = credential['claims']
            event = claims['event']
            if (claims['tool'] != 'query_learned_material' or
                    claims['arguments_hash'] != hashlib.sha256(canonical(query)).hexdigest() or
                    event['sender'] != source['user_id'] or event['chat'] != source['chat_id'] or
                    event['event_id'] != source['message_id']):
                raise ValueError('school_credential_required')
        except (KeyError, TypeError):
            raise ValueError('school_credential_required') from None
        setting = self.config.get('school', {})
        path = setting.get('socket')
        if not isinstance(path, str) or not path.startswith('/'):
            raise DeskError('configuration_error', 'unavailable')
        from adapters.secretary_school.broker import BrokerClient
        try:
            result = BrokerClient(path, timeout=timeout).call_sync('query_learned_material', query, credential)
        except TimeoutError:
            raise DeskError('timeout', 'unknown') from None
        except (ValueError, OSError):
            raise DeskError('broker_error', 'unknown') from None
        if result['status'] not in ('ok', 'partial'):
            return failure('unknown', 'broker_refused_or_unavailable')
        return {'status': 'ok' if result['status'] == 'ok' else 'partial', 'data': result, 'error': None}

    def handle(self, message):
        if not isinstance(message, dict):
            return rpc_error(None, -32600, 'Invalid request')
        ident, method = message.get('id'), message.get('method')
        if 'id' not in message:
            return None
        params = message.get('params', {})
        if not isinstance(params, dict):
            return rpc_error(ident, -32602, 'Invalid params')
        if method == 'initialize':
            version = params.get('protocolVersion')
            if version not in ('2024-11-05', '2025-03-26', '2025-06-18'):
                version = '2024-11-05'
            result = {'protocolVersion': version, 'capabilities': {'tools': {}},
                      'serverInfo': {'name': 'mimi-desk', 'version': '1.0.0'}}
        elif method == 'ping':
            result = {}
        elif method == 'tools/list':
            result = {'tools': [{'name': name, 'description': (
                'Query already learned school material via signed broker (no chat/write/enrollment).'
                if name == 'ask_school' else 'Delegate a task to the local %s specialist.' % profile),
                'inputSchema': {'type': 'object', 'properties': {
                    'task': {'type': 'string', 'minLength': 1, 'maxLength': 2000 if name == 'ask_school' else 24000},
                    'context': {'type': 'string', 'maxLength': 8000}},
                    'required': ['task'], 'additionalProperties': False}}
                for name, profile in PROFILES.items()]}
        elif method == 'tools/call':
            name = params.get('name')
            if not isinstance(name, str) or name not in PROFILES:
                return rpc_error(ident, -32602, 'Unknown tool')
            data = self.call_tool(name, params.get('arguments', {}))
            result = {'content': [{'type': 'text', 'text': json.dumps(data, ensure_ascii=False)}],
                      'isError': data['status'] not in ('ok', 'partial')}
        else:
            return rpc_error(ident, -32601, 'Method not found')
        return {'jsonrpc': '2.0', 'id': ident, 'result': result}


def rpc_error(ident, code, message):
    return {'jsonrpc': '2.0', 'id': ident, 'error': {'code': code, 'message': message}}


def serve(desk, incoming=None, outgoing=None):
    incoming = sys.stdin if incoming is None else incoming
    outgoing = sys.stdout if outgoing is None else outgoing
    for line in incoming:
        try:
            if len(line) > 128 * 1024:
                raise ValueError('request_too_large')
            reply = desk.handle(json.loads(line))
        except ValueError:
            reply = rpc_error(None, -32700, 'Invalid JSON')
        except Exception:
            # A malformed or unexpectedly failing request must not terminate stdio
            # serving; keep processing the next line and avoid leaking details.
            reply = rpc_error(None, -32603, 'Internal error')
        if reply is not None:
            outgoing.write(json.dumps(reply, ensure_ascii=False) + '\n')
            outgoing.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True)
    options = parser.parse_args()
    try:
        with open(options.config, encoding='utf-8') as stream:
            desk = Desk(json.load(stream))
    except (ValueError, OSError):
        sys.stderr.write('mimi-desk: invalid or unreadable configuration\n')
        return 78
    serve(desk)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
