#!/usr/bin/env python3
"""Bounded A10 canary; no Store, config discovery, adapter, or DB is opened.

The controller supplies PYTHONPATH=<private-candidate>/core:<private-candidate>.
That tree must retain installed schema18 Core and dependencies, overlay only
packager/volumes/ports/runtime plus the narrow service patch, and contain copied
tests.fakes. This script neither builds that tree nor substitutes main Core.

Default: package and reassemble locally, without constructing a notifier.
  python -B /path/to/wecom_moodle_smoke.py [--private-root /new/private/run]
Explicit send (existing consumer/spool only; also enqueues publisher labels):
  python -B /path/to/wecom_moodle_smoke.py --live-send \
    --chat "$A10_CHAT" --outbox "$A10_OUTBOX" --private-root "$A10_PRIVATE"
After timeout/interruption, retain the SAME root/spool and only reconcile:
  python -B /path/to/wecom_moodle_smoke.py --reconcile-only \
    --chat "$A10_CHAT" --outbox "$A10_OUTBOX" --private-root "$A10_PRIVATE"
Never restart an uncertain send with a new root/IDs. Reconciliation cannot send.

JSON stdout contains synthetic sample facts, IDs and stages only. Exit codes:
0 = requested local/adapter gate passed; 1 = validation/environment failure;
2 = explicit delivery failure; 3 = unknown/timeout; 130 = interrupted.
Phone download/reassembly always remains pending, including on exit 0.
"""
import argparse
from collections import Counter
import hashlib
import importlib
import io
import json
import logging
import os
from pathlib import Path
import random
import stat
import sys
import tempfile
import time
import uuid
import zipfile

SAMPLE_BYTES = 30_000_123
SAMPLE_SEED = 20261019
VOLUME_LIMIT = 20_000_000
STATE_NAME = 'a10-smoke.json'


class SmokeError(Exception):
    def __init__(self, code, exit_code=1):
        self.code, self.exit_code = code, exit_code


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise SmokeError('invalid_arguments')  # argparse text can echo input.


def require(condition, code):
    if not condition:
        raise SmokeError(code)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def emit(state, exit_code=None, error=None):
    # Never print binding, receipt bodies, paths, exception text or environment.
    summary = {k: state[k] for k in ('phase', 'sample', 'parts', 'adapter_ack',
                                    'phone_download', 'schema') if k in state}
    if exit_code is not None:
        summary['exit'] = exit_code
    if error is not None:
        summary['error'] = error
    print(json.dumps(summary, sort_keys=True), flush=True)


def save(root, state):
    fd, name = tempfile.mkstemp(prefix='.a10-', dir=root)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(state, stream, sort_keys=True, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, root / STATE_NAME)
        fd = os.open(root, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def private_root(value, *, existing=False):
    if value is None:
        # Resolve macOS /var aliases before handing a path to private staging.
        return Path(tempfile.mkdtemp(prefix='a10-moodle-')).resolve()
    root = Path(value)
    require(root.is_absolute() and root.resolve() == root, 'absolute_canonical_root_required')
    if not existing:
        root.mkdir(mode=0o700)  # No exist_ok: an old run is never re-published.
    info = root.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid()
            and not info.st_mode & 0o077, 'private_root_required')
    return root


def load_components():
    # Fail BEFORE importing fakes/runtime (which import Store, never construct it).
    contracts = importlib.import_module('assisthub_core.contracts')
    require(contracts.SCHEMA_VERSION == 18, 'schema18_required')
    tree = Path(contracts.__file__).resolve().parents[2]
    require(Path(contracts.__file__).resolve() == tree / 'core/assisthub_core/contracts.py',
            'candidate_core_layout_required')
    modules = {}
    for short in ('tests.fakes', 'packager', 'runtime'):
        module = importlib.import_module('adapters.moodle_gateway.' + short)
        expected = tree / 'adapters/moodle_gateway' / (short.replace('.', '/') + '.py')
        require(Path(module.__file__).resolve() == expected, 'mixed_candidate_tree')
        modules[short] = module
    for name in ('adapters.moodle_gateway.volumes', 'adapters.moodle_gateway.ports',
                 'adapters.moodle_gateway.service', 'adapters.p34_host.documents',
                 'adapters.p34_host.private', 'adapters.notify.factory',
                 'adapters.notify.outbox', 'adapters.notify.receipts', 'assisthub_core.store'):
        module = importlib.import_module(name)
        base = tree / 'core' if name.startswith('assisthub_core.') else tree
        require(Path(module.__file__).resolve() == base / (name.replace('.', '/') + '.py'),
                'mixed_candidate_tree')
    return modules


def reassemble(parts, reader, raw):
    """Check every outer ZIP, contiguous chunk and both inner/raw digests."""
    chunks, archive_identity, offset = [], None, 0
    require(len(parts) >= 2, 'multiple_volumes_required')
    for number, part in enumerate(parts, 1):
        data = reader(part['package_ref'])['content']
        require(0 < len(data) == part['bytes'] <= VOLUME_LIMIT
                and digest(data) == part['sha256'], 'volume_integrity_failed')
        require(part['number'] == number and part['total'] == len(parts), 'part_order_failed')
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            chunk_name = 'chunk-%06d.bin' % number
            require(sorted(archive.namelist()) == sorted([chunk_name, 'manifest.json']),
                    'volume_members_failed')
            manifest = json.loads(archive.read('manifest.json'))
            chunk = archive.read(chunk_name)
        require(manifest['number'] == number and manifest['total'] == len(parts)
                and manifest['part'] == {'number': number, 'total': len(parts)}
                and manifest['offset'] == offset and bool(chunk)
                and digest(chunk) == manifest['chunk_sha256'], 'chunk_integrity_failed')
        identity = (manifest['bytes'], manifest['sha256'], manifest['original_name'])
        if archive_identity is None:
            archive_identity = identity
        require(identity == archive_identity, 'archive_manifest_mismatch')
        chunks.append(chunk)
        offset += len(chunk)
    content = b''.join(chunks)
    require(len(content) == archive_identity[0] and digest(content) == archive_identity[1],
            'inner_archive_integrity_failed')
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        restored = archive.read('originals/1-a10.bin')
        manifest = json.loads(archive.read('manifest.json'))
        require(manifest['files'] == [dict(path='originals/1-a10.bin', sha256=digest(raw),
                bytes=len(raw), mime='application/octet-stream')], 'inner_manifest_failed')
    require(restored == raw and digest(restored) == digest(raw), 'raw_integrity_failed')
    return dict(bytes=len(content), sha256=digest(content))


def package_local(root, modules):
    # Fixed PRNG seed makes the synthetic bytes and package identities reproducible.
    raw = random.Random(SAMPLE_SEED).randbytes(SAMPLE_BYTES)
    fixture = modules['tests.fakes'].bundle()
    ev = modules['tests.fakes'].evidence(digest(raw), 'blob:' + digest(raw))
    ev.update(original_name='a10.bin', mime='application/octet-stream')
    fixture['evidence_refs'] = [ev]
    package = modules['packager'].OriginalPackager(lambda material: raw, wecom=True).build(fixture, root)
    require(not package['external_handoff'], 'unexpected_external_handoff')
    reader = lambda ref: modules['runtime'].read_original_package(root, ref)
    inner = reassemble(package['parts'], reader, raw)
    return dict(bytes=len(raw), sha256=digest(raw), seed=SAMPLE_SEED, inner_archive=inner,
                local_reassembly='passed'), package['parts']


def delivery_id(package_ref, binding):
    return 'moodle:' + digest(json.dumps(dict(package_ref=package_ref, binding=binding),
                                         sort_keys=True, separators=(',', ':')).encode())


def make_publisher(root, modules, chat, spool):
    from adapters.moodle_gateway.ports import DocumentPublisher, MoodleLarkFiles
    from adapters.p34_host.documents import OutboxDocuments
    docs = MoodleLarkFiles.from_environment(chat=chat, state_dir=root / 'publisher-state',
        environ={'ASSISTHUB_NOTIFY_BACKEND': 'wecom', 'ASSISTHUB_WECOM_OUTBOX': str(spool)})
    require(isinstance(docs, OutboxDocuments) and docs.backend == 'wecom'
            and docs.notifier.spool_dir == spool and docs.notifier.source == 'moodle_gateway',
            'real_outbox_documents_required')
    publisher = DocumentPublisher(docs,
        lambda ref: modules['runtime'].read_original_package(root, ref), {'chat_ref': chat})
    return docs, publisher


def capture_ids(docs, parts):
    """Read only the known OutboxDocuments journal fields for THIS run."""
    from adapters.p34_host.private import load_json
    for part in parts:
        path = docs._path(part['delivery_id'])
        if not path.exists():
            continue  # Fence may exist but upload/enqueue may have failed.
        record = load_json(path)
        require(record['chat'] == docs.chat and record['sha'] == part['sha256'],
                'document_state_mismatch')
        mid = record['message_id']
        if mid is not None:
            require(str(uuid.UUID(mid)) == mid, 'outbox_id_invalid')
        require(part.get('outbox_id') in (None, mid), 'outbox_id_changed')
        part['outbox_id'] = mid


def verify_spool_media(state, docs, spool):
    from adapters.p34_host.private import load_json
    media = {}
    for part in state['parts']:
        record = load_json(docs._path(part['delivery_id']))
        path = Path(record['file_key'])
        require(path.parent == spool / 'media' and not path.is_symlink(), 'spool_media_path_failed')
        info = path.stat()
        require(stat.S_ISREG(info.st_mode) and info.st_size == part['bytes'] <= VOLUME_LIMIT,
                'spool_media_size_failed')
        media[part['package_ref']] = path
    raw = random.Random(SAMPLE_SEED).randbytes(SAMPLE_BYTES)
    inner = reassemble(state['parts'], lambda ref: {'content': media[ref].read_bytes()}, raw)
    require(inner == state['sample']['inner_archive'], 'spool_inner_archive_mismatch')
    state['sample']['spool_media_local_reassembly'] = 'passed'


def poll(root, state, docs, publisher, spool, chat, timeout, interval):
    from adapters.notify.receipts import read_receipt
    deadline = time.monotonic() + timeout
    expected = Counter((p['sha256'], p['bytes']) for p in state['parts'])
    while True:
        updates = publisher.reconcile()  # Reads existing fences; never publishes.
        capture_ids(docs, state['parts'])
        if Counter((u['sha256'], u['bytes']) for u in updates) != expected:
            raise SmokeError('publisher_fence_set_mismatch_no_resend', 3)
        statuses = []
        for part in state['parts']:
            mid = part.get('outbox_id')
            receipt = read_receipt(mid, spool) if mid else None
            status = receipt['status'] if receipt else 'pending'
            if receipt:
                require(receipt.get('to') == 'chat:' + chat
                        and receipt.get('source') == 'moodle_gateway'
                        and receipt.get('dedupe_key') == part['delivery_id'], 'receipt_binding_mismatch')
                if status == 'sent':
                    require(receipt.get('chat_id') == chat, 'receipt_chat_mismatch')
            part['receipt_status'] = status
            statuses.append(status)
        if any(s in ('failed', 'rejected') for s in statuses) or any(u['status'] == 'failed' for u in updates):
            state['adapter_ack'] = 'failed'
            save(root, state)
            raise SmokeError('delivery_failed_preserve_state', 2)
        # Do not promote a dedupe/ambiguous receipt to this strict sent gate.
        if any(s in ('delivery_unknown', 'deduplicated') for s in statuses):
            state['adapter_ack'] = 'unknown'
            save(root, state)
            raise SmokeError('receipt_unknown_reconcile_only_no_resend', 3)
        if all(s == 'sent' for s in statuses) and all(u['status'] == 'delivered' for u in updates):
            state['phase'], state['adapter_ack'] = 'adapter_ack', 'passed'
            save(root, state)
            return
        save(root, state)
        if time.monotonic() >= deadline:
            state['adapter_ack'] = 'unknown'
            save(root, state)
            raise SmokeError('receipt_timeout_reconcile_only_no_resend', 3)
        time.sleep(min(interval, max(0, deadline - time.monotonic())))


def arguments(argv):
    parser = Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--live-send', action='store_true')
    mode.add_argument('--reconcile-only', action='store_true')
    parser.add_argument('--private-root')
    parser.add_argument('--chat', help='Explicit bare verified WeCom destination; never inferred')
    parser.add_argument('--outbox', help='Absolute existing spool, including tmp/new/sent/failed/media')
    parser.add_argument('--timeout', type=int, default=180, help='Receipt wait seconds, 1..600')
    parser.add_argument('--poll-interval', type=float, default=1.0, help='Receipt poll seconds, 0.1..10')
    args = parser.parse_args(argv)
    require(1 <= args.timeout <= 600 and 0.1 <= args.poll_interval <= 10, 'invalid_poll_bounds')
    if args.live_send or args.reconcile_only:
        require(args.private_root and args.chat and args.outbox, 'explicit_root_chat_outbox_required')
        require(args.chat == args.chat.strip() and not args.chat.startswith('chat:')
                and all(ord(c) >= 32 and not c.isspace() for c in args.chat), 'bare_chat_required')
        spool = Path(args.outbox)
        require(spool.is_absolute() and spool.resolve() == spool
                and all((spool / name).is_dir() for name in ('', 'tmp', 'new', 'sent', 'failed', 'media')),
                'existing_spool_required')
    else:
        require(args.chat is None and args.outbox is None, 'send_options_require_explicit_mode')
    return args


def main(argv=None):
    sys.dont_write_bytecode = True
    logging.disable(logging.CRITICAL)
    os.umask(0o077)
    state = dict(phase='preflight', adapter_ack='not_requested', phone_download='pending')
    root = None
    can_save = False
    try:
        args = arguments(argv)
        modules = load_components()
        state['schema'] = 18
        root = private_root(args.private_root, existing=args.reconcile_only)
        can_save = not args.reconcile_only
        if args.reconcile_only:
            from adapters.p34_host.private import load_json
            loaded = load_json(root / STATE_NAME)
            require(isinstance(loaded, dict) and loaded.get('schema') == 18
                    and loaded.get('mode') == 'live' and len(loaded.get('parts', [])) >= 2,
                    'live_run_state_required')
            state = loaded
            can_save = True
        else:
            state['phase'] = 'package_local'
            sample, parts = package_local(root, modules)
            state.update(sample=sample, mode='live' if args.live_send else 'package', parts=[
                {k: p[k] for k in ('package_ref', 'sha256', 'bytes', 'number', 'total')} for p in parts])
            if args.live_send:
                for part in state['parts']:
                    part.update(delivery_id=delivery_id(part['package_ref'], {'chat_ref': args.chat}), outbox_id=None)
            save(root, state)
            emit(state)
        if args.live_send or args.reconcile_only:
            for part in state['parts']:
                require(part['delivery_id'] == delivery_id(part['package_ref'], {'chat_ref': args.chat}),
                        'run_binding_mismatch')
            docs, publisher = make_publisher(root, modules, args.chat, Path(args.outbox))
            state['adapter_ack'] = 'pending'
            if args.live_send:
                state['phase'] = 'publish'
                save(root, state)  # Fixed part/delivery IDs exist before effects.
                for part in state['parts']:
                    try:
                        result = publisher.publish(part['package_ref'], {'chat_ref': args.chat})
                    finally:
                        capture_ids(docs, state['parts'])
                        save(root, state)
                    require(result['sha256'] == part['sha256'] and result['bytes'] == part['bytes'],
                            'published_integrity_mismatch')
                    part['publish_status'] = result['status']
                    save(root, state)
                    emit(state)
            state['phase'] = 'reconcile'
            save(root, state)
            poll(root, state, docs, publisher, Path(args.outbox), args.chat, args.timeout, args.poll_interval)
            state['phase'] = 'spool_media_local_reassembly'
            verify_spool_media(state, docs, Path(args.outbox))
            state['phase'] = 'adapter_ack_local_reassembly'
            save(root, state)
        emit(state, 0)
        return 0
    except (Exception, KeyboardInterrupt) as exc:
        code = exc.exit_code if isinstance(exc, SmokeError) else 130 if isinstance(exc, KeyboardInterrupt) else 1
        error = exc.code if isinstance(exc, SmokeError) else type(exc).__name__
        if state.get('adapter_ack') == 'pending':
            state['adapter_ack'] = 'unknown'
        if root is not None and can_save:
            # Preserve journals and spool even when capture/save itself fails.
            state['failure'] = dict(phase=state['phase'], error=error, exit=code)
            try:
                save(root, state)
            except Exception as save_exc:
                emit(state, 1, 'state_save_failed_' + type(save_exc).__name__)
        emit(state, code, error)
        return code


if __name__ == '__main__':
    raise SystemExit(main())
