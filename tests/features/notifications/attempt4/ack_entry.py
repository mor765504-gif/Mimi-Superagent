"""Test-owned U12 ACK entry. No credentials, account setup or standalone sender.

Backend imports use C0's explicitly staged PYTHONPATH. Plan/inspect never load a
host factory. Live factory MUST return existing host objects, never connect/setup.
"""
import argparse
import asyncio
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
import importlib
import json
import os
from pathlib import Path
import sqlite3
from urllib.parse import quote

TEXT = 'UI26 隔离验收测试，请忽略。'
KEY = 'ui26-u12-a4-one-explicit-notification'
STOP = Path.home() / '.control-plane/failover/STOP_REQUESTED'


def check_stop():
    if STOP.exists():
        raise RuntimeError('stop_requested')


@dataclass(frozen=True)
class Authorization:
    platform: str
    profile: str
    recipient: str

    def validate(self):
        if self.platform != 'wecom':
            raise ValueError('existing_consumer_requires_wecom_no_platform_substitution')
        for value in (self.profile, self.recipient):
            if not isinstance(value, str) or not value.strip() or value != value.strip():
                raise ValueError('explicit_profile_and_recipient_required')
        if self.recipient == 'owner' or self.recipient.startswith('chat:'):
            raise ValueError('recipient_requires_exact_native_id_not_ambient_owner')


@dataclass(frozen=True)
class HostPorts:
    # All input originates in C0's trusted runtime, never browser/request fields.
    identity_for: object
    selector: str
    sources: object
    reference: dict
    connections: object
    send_grant: dict
    adapter_provider: object
    gateway_loop: object


def save(path, value):
    # Exclusive creation: preserve every attempt artifact and uncertain state.
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write('\n')
        stream.flush()
        os.fsync(stream.fileno())
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def brief(item):
    return {key: item.get(key) for key in (
        'notification_id', 'outbox_id', 'status', 'delivered',
        'remote_receipt_id', 'read_at', 'receipt_error')}


def inspect(root):
    """Read only this exact attempt; no Store constructor, factory, scan or drain."""
    root = Path(root).resolve(strict=True)
    marker = json.loads((root / 'attempt.json').read_text())
    if marker.get('kind') != 'u12-a4-isolated':
        raise ValueError('isolated_attempt_marker_required')
    result = {'mode': 'inspect', 'send': False, 'attempt_marker': True,
              'adapter_attempted': (root / 'adapter-attempt.json').is_file()}
    if (root / 'result.json').is_file():
        result['recorded'] = json.loads((root / 'result.json').read_text())
    db = root / 'core.sqlite3'
    if db.is_file():
        conn = sqlite3.connect('file:' + quote(str(db), safe='/') + '?mode=ro', uri=True)
        try:
            result['items'] = [dict(zip(('notification_id', 'outbox_id', 'phase', 'read_at'), row))
                for row in conn.execute('''SELECT n.notification_id,n.outbox_id,n.phase,r.read_at
                  FROM ui26_notifications n LEFT JOIN ui26_notification_reads r
                  ON n.notification_id=r.notification_id AND n.principal=r.principal
                  AND n.profile=r.profile''')]
            # Exact UUID lookups, never enumerate another spool or recipients.
            result['receipts'] = []
            for item in result['items']:
                for folder in ('sent', 'failed'):
                    path = root / 'spool' / folder / (item['outbox_id'] + '.receipt.json')
                    if path.is_file():
                        receipt = json.loads(path.read_text())
                        result['receipts'].append({k: receipt.get(k) for k in (
                            'id', 'status', 'attempts', 'remote_receipt_id', 'duplicate_of')})
        finally:
            conn.close()
    return result


class OneAttemptAdapter:
    """Forward the real response unchanged; constrain the single test effect."""
    def __init__(self, adapter, authorization, root):
        self.adapter, self.authorization, self.root = adapter, authorization, root
        self.calls = 0

    @property
    def is_connected(self):
        return self.adapter.is_connected

    @property
    def _ws(self):
        return self.adapter._ws

    async def _send_proactive_markdown(self, chat, content):
        check_stop()
        if self.calls or chat != self.authorization.recipient or content != TEXT:
            raise RuntimeError('one_exact_effect_only')
        save(self.root / 'adapter-attempt.json', {'attempts': 1, 'retry_permitted': False})
        self.calls += 1
        return await self.adapter._send_proactive_markdown(chat, content)


def drain(consumer, loop):
    """Caller runs on Core/host thread; actual consumer runs on adapter's loop."""
    check_stop()
    try:
        if asyncio.get_running_loop() is loop:
            raise RuntimeError('invoke_from_host_thread_not_gateway_loop')
    except RuntimeError as error:
        if str(error) == 'invoke_from_host_thread_not_gateway_loop':
            raise
    if loop is None or not loop.is_running() or loop.is_closed():
        raise RuntimeError('existing_gateway_loop_required')
    future = asyncio.run_coroutine_threadsafe(consumer.process_once(), loop)
    try:
        future.result(timeout=45)
    except FutureTimeout:
        # The effect may still finish. Do not cancel, retry or invent a receipt.
        raise RuntimeError('consumer_in_flight_unknown_inspect_only') from None


def run_once(root, authorization, ports, *, fixture=False):
    """Explicitly authorized invocation only; fixture=True never proves live ACK."""
    check_stop()
    authorization.validate()
    from assisthub_core.store import Store
    from adapters.ui26_connections import ConnectionService
    from adapters.notify.ui26_notifications import (
        NotificationService, NotificationSources, TrustedChannels, ReservedOutbox, reference)
    from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer, connected
    if not isinstance(ports.sources, NotificationSources) or not isinstance(ports.connections, ConnectionService):
        raise TypeError('actual_sources_and_U07_connection_service_required')
    if ports.gateway_loop is None or not ports.gateway_loop.is_running():
        raise RuntimeError('existing_gateway_loop_required')
    identity = ports.identity_for(ports.selector)
    if (identity.get('authenticated') is not True or not identity.get('principal')
            or identity.get('profile') != authorization.profile):
        raise ValueError('authorized_profile_mismatch')
    grant = dict(ports.send_grant)
    if (set(grant) != {'label', 'to', 'binding_target'}
            or grant['to'] != 'chat:' + authorization.recipient
            or not grant['binding_target'].startswith(authorization.profile + '/')):
        raise ValueError('explicit_host_send_grant_mismatch')
    channels = TrustedChannels(ports.connections, {
        (identity['principal'], identity['profile']): {'acceptance': grant}})
    # Read-only actual U07 binding/current permission + separate explicit grant.
    channels.resolve(identity, 'acceptance')
    ref = reference(ports.reference, identity)
    if ports.sources.resolve(identity, ref)['content'] != TEXT:
        raise ValueError('authoritative_source_must_equal_exact_synthetic_text')
    adapter = ports.adapter_provider()
    if not connected(adapter):
        raise RuntimeError('existing_connected_adapter_required')
    if grant['binding_target'] != authorization.profile + '/' + str(getattr(adapter, '_bot_id', '')):
        raise ValueError('adapter_must_match_current_U07_profile_bot_binding')
    root = Path(root).absolute()
    root.mkdir(mode=0o700, parents=False, exist_ok=False)
    save(root / 'attempt.json', {'kind': 'u12-a4-isolated', 'fixture': fixture,
         'platform': authorization.platform, 'profile': authorization.profile,
         'reference': ref, 'dedupe_key': KEY, 'max_attempts': 1})
    result = {'layer': 'fixture' if fixture else 'authorized_external', 'status': 'FAIL',
              'checks': {}, 'retry_permitted': False}
    store = None
    guarded = OneAttemptAdapter(adapter, authorization, root)
    try:
        store = Store(root / 'core.sqlite3', root / 'blobs')
        notifier = ReservedOutbox(root / 'spool', source='ui26')
        def service():
            return NotificationService(store, notifier, ports.sources, channels)
        current = service()
        payload = dict(reference=ref, channel_id='acceptance', dedupe_key=KEY, action='notify')
        first = current.submit(identity, payload)
        item = first['item']
        result['initial'] = brief(item)
        result['checks']['queued_unconfirmed'] = item['status'] == 'queued' and item['delivered'] is False
        consumer = OutboxConsumer(root / 'spool', lambda: guarded)
        # Exactly one initial tick, including explicit rejection. No auto retry.
        drain(consumer, ports.gateway_loop)
        projected = current.list(identity)['items'][0]
        result['receipt_projection'] = brief(projected)
        result['checks']['remote_ack'] = (projected['status'] == 'sent'
            and projected['delivered'] is True and bool(projected['remote_receipt_id'])
            and guarded.calls == 1)
        if not result['checks']['remote_ack']:
            result['remaining'] = 'No confirmed ACK; preserve queued/UNKNOWN/failed state. Inspection only; no retry.'
            return result
        # Re-resolve current trusted identity and permissions; no browser body.
        identity = ports.identity_for(ports.selector)
        replay = current.submit(identity, payload)
        result['checks']['same_key_same_ids'] = (replay['replayed'] is True
            and replay['item']['outbox_id'] == item['outbox_id']
            and replay['item']['notification_id'] == item['notification_id'])
        # A second tick is safe ONLY if replay published nothing.
        queue_empty = not any((root / 'spool' / 'new').iterdir())
        result['checks']['replay_published_nothing'] = queue_empty
        if queue_empty:
            drain(OutboxConsumer(root / 'spool', lambda: guarded), ports.gateway_loop)
        result['checks']['one_adapter_call'] = guarded.calls == 1
        read = current.mark_read(identity, item['notification_id'])['item']
        store.close()
        store = Store(root / 'core.sqlite3', root / 'blobs')
        reopened = service().list(ports.identity_for(ports.selector))['items'][0]
        result['reopened'] = brief(reopened)
        result['checks']['read_persists_after_reopen'] = (bool(read['read_at'])
            and reopened['read_at'] == read['read_at'] and reopened['delivered'] is True)
        result['status'] = 'PASS' if all(result['checks'].values()) else 'FAIL'
        return result
    except Exception as error:
        # Never log arbitrary exception/SDK payloads that might contain secrets.
        result['error_type'] = type(error).__name__
        result['remaining'] = 'Incomplete observation; inspect preserved state. No retry/new key/new root.'
        return result
    finally:
        if store is not None:
            store.close()
        result['adapter_calls'] = guarded.calls
        save(root / 'result.json', result)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--send', action='store_true')
    modes.add_argument('--inspect', action='store_true')
    parser.add_argument('--root', type=Path)
    parser.add_argument('--authorized-platform')
    parser.add_argument('--authorized-profile')
    parser.add_argument('--recipient')
    parser.add_argument('--host-factory', help='C0 existing-runtime module:function; no credential arguments')
    args = parser.parse_args(argv)
    check_stop()
    if args.inspect:
        if args.root is None:
            parser.error('--inspect requires --root')
        result = inspect(args.root)
    elif not args.send:
        result = {'mode': 'plan', 'send': False, 'text': TEXT,
            'requires': ['user exact platform/profile/recipient authorization',
                'fresh isolated root', 'actual U07 current binding plus explicit send grant',
                'authoritative synthetic source reference', 'existing adapter and its running gateway loop'],
            'runtime_gap': 'Standalone CLI cannot access another process gateway adapter; C0 must supply existing in-process invocation port.'}
    else:
        if not all((args.root, args.authorized_platform, args.authorized_profile, args.recipient, args.host_factory)):
            parser.error('--send requires --root/--authorized-platform/--authorized-profile/--recipient/--host-factory')
        auth = Authorization(args.authorized_platform, args.authorized_profile, args.recipient)
        auth.validate()
        if args.root.exists():
            parser.error('attempt root already exists: inspection only, never retry')
        module, function = args.host_factory.split(':', 1)
        ports = getattr(importlib.import_module(module), function)(auth)
        result = run_once(args.root, auth, ports)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get('status', 'PASS') == 'PASS' else 1


if __name__ == '__main__':
    try:
        code = main()
    except Exception as error:
        # Host/source/SDK exceptions are not safe to print verbatim.
        print(json.dumps({'status': 'FAIL', 'error_type': type(error).__name__,
            'remaining': 'Host preflight unavailable; inspect retained attempt if present. No retry.'}))
        code = 1
    raise SystemExit(code)
