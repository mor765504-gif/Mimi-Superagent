"""Local persistent ports + real guarded consumers; no network or real sends."""
import hashlib
import io
import json
import stat
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import urlsplit
from unittest.mock import patch

import pytest

from adapters.share_intake import content_export, download_server, signer
from adapters.share_intake.cache import SNAPSHOT_TTL, SnapshotStore
from adapters.share_intake.delivery_recovery import recovery_plan, require_current

SECRET = b'local-fixture-only'
RAW = b'original fixture bytes'


@pytest.fixture
def host(tmp_path):
    # Import here so the initial RED run records every test node, not just collection.
    from adapters.share_intake.release_authority import (
        ShareAuthorityState, ShareReleaseAuthority, ShareReceiptJournal, make_download_context)
    root = tmp_path.resolve()
    now = datetime.now(timezone.utc)
    store = SnapshotStore(root)
    source = root / 'source'; source.write_bytes(RAW)
    material = dict(kind='original', sha256=hashlib.sha256(RAW).hexdigest(), selected=True)
    meta = store.create_file(source, dict(material_ref=material, content_type='text/plain'), now)
    state = ShareAuthorityState(root / 'authority', principal='owner')
    authority = ShareReleaseAuthority(state, store=store, channels={'link': 'chat-fixed'},
                                      clock=lambda: now.timestamp())
    h = SimpleNamespace(root=root, now=now, store=store, meta=meta, sid=meta['snapshot_id'],
        state=state, authority=authority, journal=ShareReceiptJournal(root / 'receipts'),
        State=ShareAuthorityState, Authority=ShareReleaseAuthority, Journal=ShareReceiptJournal,
        context=make_download_context, source=source)
    authority.clock = lambda: h.now.timestamp()
    return h


def binding(h, operation='download', **fields):
    if operation in ('publish', 'deliver'):
        fields = dict(destination='chat-fixed', idempotency_key='request-1', **fields)
    return h.authority.binding_for(h.sid, operation=operation, **fields)


def link(h, *, at=None):
    # Trusted issuance precedes signing; the HTTP callback must never issue.
    binding(h)
    url, _ = signer.download_url('https://fixture.invalid', SECRET, h.sid, at or h.now)
    p = urlsplit(url)
    return p.path + '?' + p.query


def http(h, path=None, context=None):
    class Connection:
        def __init__(self): self.output = io.BytesIO()
        def makefile(self, *a, **k):
            return io.BytesIO(('GET ' + (path or link(h)) + ' HTTP/1.0\r\nHost: fixture.invalid\r\n\r\n').encode())
        def sendall(self, data): self.output.write(data)
    connection = Connection()
    handler = download_server.make_http_handler(h.store, SECRET, now=lambda: h.now,
        download_context=context or h.context(h.store, h.authority))
    handler(connection, ('127.0.0.1', 1234), object())
    return connection.output.getvalue()


def status(response):
    return int(response.split(b' ', 2)[1])


def complete(h, b, sends):
    plan = recovery_plan(b, receipts=h.journal, authority=h.authority)
    if plan['action'] == 'ready':
        h.journal.begin(b)
        require_current(h.authority, b, operation=b.operation)
        sends.append(b)  # synthetic transport only
        h.journal.confirm(b, 'fixture-receipt')
    return plan


def test_real_store_http_context_200_then_revoke_403(host):
    response = http(host)
    assert status(response) == 200 and response.endswith(RAW)
    host.state.revoke(host.sid, reason='owner request')
    assert status(http(host)) == 403


def test_context_runs_only_after_signature_check(host):
    seen = []
    real = host.context(host.store, host.authority)
    def context(handler):
        seen.append(handler.snapshot_id)
        return real(handler)
    assert status(http(host, context=context)) == 200
    assert seen == [host.sid]
    # Time spent in the callback must not extend the signed locator lifetime.
    def slow_context(handler):
        result = real(handler)
        host.now += timedelta(hours=2)
        return result
    assert status(http(host, context=slow_context)) == 410
    for path in ('/', link(host) + '&sig=duplicate', link(host).split('?')[0], link(host) + 'bad'):
        seen.clear()
        assert status(http(host, path, context)) in (403, 404)
        assert seen == []


def test_context_rejects_unverified_handler_or_other_store(host):
    callback = host.context(host.store, host.authority)
    with pytest.raises((ValueError, PermissionError, AttributeError)):
        callback(SimpleNamespace(path=link(host)))
    with pytest.raises((ValueError, PermissionError)):
        host.context(SnapshotStore(host.root / 'other'), host.authority)


def test_rotation_denies_old_binding_and_old_signed_link(host):
    b = binding(host)
    old_link = link(host)
    assert status(http(host, old_link)) == 200
    epoch = host.state.rotate_epoch(reason='restore')
    assert epoch != b.epoch
    assert download_server.download_response_guarded(host.store, SECRET, old_link, host.now,
        binding=b, authority=host.authority)[0] == 403
    assert status(http(host, old_link)) == 403
    host.now = datetime.now(timezone.utc) + timedelta(seconds=1)
    host.meta = host.store.create(RAW, {}, host.now); host.sid = host.meta['snapshot_id']
    assert status(http(host)) == 200


def test_rotation_resigns_still_valid_snapshot_and_keeps_old_url_denied(host):
    old_link = link(host)
    old = binding(host)
    assert status(http(host, old_link)) == 200
    host.state.rotate_epoch(reason='restore')
    host.now += timedelta(seconds=2)  # a distinct exp in the unchanged URL format
    fresh_link = link(host)
    assert fresh_link != old_link
    assert status(http(host, fresh_link)) == 200
    assert host.authority.authorize(old) is False
    assert status(http(host, old_link)) == 403


def test_rotation_same_microsecond_new_snapshot_downloads(host):
    # Rotation at .2 us, creation at .3 us, serialized metadata at .0 us.
    instant = 2000.0000002
    with patch('adapters.share_intake.release_authority.time.time', return_value=instant):
        host.state.rotate_epoch(reason='restore')
    host.now = datetime.fromtimestamp(2000.0000003, timezone.utc)
    host.meta = host.store.create(RAW, {}, host.now)
    host.sid = host.meta['snapshot_id']
    host.authority.clock = lambda: 2000.0000003
    assert status(http(host)) == 200


def test_download_issuance_survives_restart_but_unrecorded_url_is_denied(host):
    issued = link(host)
    host.state = host.State(host.root / 'authority', principal='owner')
    host.authority = host.Authority(host.state, store=host.store,
        channels={'link': 'chat-fixed'}, clock=lambda: host.now.timestamp())
    assert status(http(host, issued)) == 200
    url, _ = signer.download_url('https://fixture.invalid', SECRET, host.sid,
                                 host.now + timedelta(seconds=5))
    parsed = urlsplit(url)
    unissued = parsed.path + '?' + parsed.query
    before = (host.root / 'authority' / 'state.json').read_bytes()
    assert status(http(host, unissued)) == 403
    assert (host.root / 'authority' / 'state.json').read_bytes() == before


def test_resigning_cannot_reuse_old_epoch_exp(host):
    old_link = link(host)
    host.state.rotate_epoch(reason='restore')
    with pytest.raises(PermissionError, match='locator_exp_already_used'):
        binding(host)
    assert status(http(host, old_link)) == 403


@pytest.mark.parametrize('write', ['issue', 'rotate', 'revoke', 'repeat_revoke'])
def test_locator_retention_on_every_locked_state_write(host, write):
    start = host.now.replace(microsecond=0)
    for seconds in range(100):
        host.now = start + timedelta(seconds=seconds)
        binding(host)
    path = host.root / 'authority' / 'state.json'
    assert len(json.loads(path.read_text())['locator_epochs'][host.sid]) == 100
    old_sid = host.sid
    future = start + timedelta(hours=48)
    # A separate sid tests removing empty per-snapshot maps as well as entries.
    host.meta = host.store.create(RAW, {}, future)
    host.sid = host.meta['snapshot_id']
    keep = {}
    row = json.loads(path.read_text())
    for age in (timedelta(hours=24), timedelta(hours=24, seconds=-1), timedelta(seconds=-3600)):
        keep[str(int((future - age).timestamp()))] = row['epoch']
    # A pre-maintenance version-2 fixture includes newer issuance alongside the
    # 100 genuinely registered old entries; setup must not itself trigger GC.
    row['locator_epochs'][host.sid] = keep
    path.write_text(json.dumps(row))
    if write == 'repeat_revoke':
        # Pre-existing revocation must still allow maintenance on the next call.
        with patch('adapters.share_intake.release_authority.time.time', return_value=start.timestamp()):
            host.state.revoke(old_sid, reason='fixture')
    host.now = future
    with patch('adapters.share_intake.release_authority.time.time', return_value=future.timestamp()):
        if write == 'issue':
            binding(host)  # idempotent registration of the unexpired exp
        elif write == 'rotate':
            host.state.rotate_epoch(reason='restore')
        else:
            host.state.revoke(old_sid, reason='fixture')
    row = json.loads(path.read_text())
    assert old_sid not in row['locator_epochs']
    assert row['locator_epochs'] == {host.sid: keep}
    assert row['max_observed_time'] == future.timestamp()
    reopened = host.State(host.root / 'authority', principal='owner')
    assert reopened.current_epoch() == row['epoch']


@pytest.mark.parametrize('write', ['issue', 'rotate', 'revoke'])
def test_locator_retention_does_not_prune_during_clock_rollback(host, write):
    binding(host)
    path = host.root / 'authority' / 'state.json'
    row = json.loads(path.read_text())
    # Persisted high-water state containing retained records (e.g. migration).
    maximum = (host.now + timedelta(hours=49)).timestamp()
    row['max_observed_time'] = maximum
    path.write_text(json.dumps(row))
    before = row['locator_epochs']
    host.now += timedelta(hours=48)
    with patch('adapters.share_intake.release_authority.time.time', return_value=host.now.timestamp()):
        if write == 'issue':
            binding(host)
        elif write == 'rotate':
            host.state.rotate_epoch(reason='clock rollback')
        else:
            host.state.revoke(host.sid, reason='clock rollback')
    row = json.loads(path.read_text())
    assert row['max_observed_time'] == maximum
    assert all(row['locator_epochs'][sid].get(exp) == epoch
               for sid, issued in before.items() for exp, epoch in issued.items())
    # Even after reopen, another lower observation must not lower the maximum.
    reopened = host.State(host.root / 'authority', principal='owner')
    with patch('adapters.share_intake.release_authority.time.time', return_value=host.now.timestamp() - 1):
        reopened.revoke(host.sid, reason='still rolled back')
    assert json.loads(path.read_text())['max_observed_time'] == maximum


def test_pruned_locator_expiry_and_new_exp_for_same_sid(host):
    start = host.now
    old_url = link(host)
    path = host.root / 'authority' / 'state.json'
    host.now += timedelta(hours=48)
    with patch('adapters.share_intake.release_authority.time.time', return_value=host.now.timestamp()):
        host.state.rotate_epoch(reason='restore')
    assert json.loads(path.read_text())['locator_epochs'] == {}
    # Signature expiry rejects before the authority callback (existing HTTP 410).
    def forbidden_context(handler):
        pytest.fail('expired URL must not reach authority context')
    assert status(http(host, old_url, forbidden_context)) == 410
    # Synthetic restored cache metadata gives the same sid a valid snapshot;
    # issuance then uses a new exp, rather than reviving the old URL.
    host.store.update_meta(host.sid, created_at=host.now.isoformat(),
                           expires_at=(host.now + SNAPSHOT_TTL).isoformat())
    fresh_url = link(host)
    assert fresh_url != old_url and status(http(host, fresh_url)) == 200
    assert status(http(host, old_url, forbidden_context)) == 410
    host.state = host.State(host.root / 'authority', principal='owner')
    host.authority = host.Authority(host.state, store=host.store,
        channels={'link': 'chat-fixed'}, clock=lambda: host.now.timestamp())
    host.now = start
    # A large rollback must not re-register a collected exp in the new epoch.
    with pytest.raises(PermissionError, match='locator_exp_already_used'):
        binding(host)
    assert status(http(host, old_url)) == 403


def test_authorize_has_no_rotation_time_or_locator_registration_gate(host):
    old = binding(host)
    epoch = host.state.rotate_epoch(reason='restore')
    # A trusted current binding satisfies the frozen four conditions, even
    # though no URL is issued in this epoch. HTTP separately requires issuance.
    assert host.authority.authorize(old.with_changes(epoch=epoch)) is True
    assert host.authority.authorize(old) is False


@pytest.mark.parametrize('damage', [None, [], {'bad-id': {}},
    {'si_' + '0'*16: {'123': 'unknown-epoch'}}, {'si_' + '0'*16: {'00123': 'old'}}])
def test_bad_locator_registry_fails_closed(host, damage):
    issued = link(host)
    path = host.root / 'authority' / 'state.json'
    row = json.loads(path.read_text())
    row['locator_epochs'] = damage
    path.write_text(json.dumps(row))
    with pytest.raises(ValueError):
        host.state.current_epoch()
    assert host.state.revocation(host.sid) is None
    assert status(http(host, issued)) == 403


def test_earlier_time_barrier_schema_is_not_silently_reinitialized(host):
    path = host.root / 'authority' / 'state.json'
    row = json.loads(path.read_text())
    row.update(version=1, not_before=host.now.timestamp())
    row.pop('locator_epochs')
    path.write_text(json.dumps(row))
    before = path.read_bytes()
    with pytest.raises(ValueError):
        host.State(host.root / 'authority', principal='owner')
    assert path.read_bytes() == before


def test_frozen_annotation_spelling(host):
    assert host.State.__init__.__annotations__['root'] == 'pathlib.Path'
    assert host.Journal.__init__.__annotations__['root'] == 'pathlib.Path'
    assert host.context.__annotations__['return'] == (
        'Callable[[http.server.BaseHTTPRequestHandler], tuple[ReleaseBinding, ShareReleaseAuthority]]')


@pytest.mark.parametrize('target', ['state', 'initialized', 'receipt', 'state_lock', 'receipt_lock'])
def test_existing_nonprivate_files_are_refused(host, target):
    b = binding(host, 'deliver')
    host.journal.begin(b)
    paths = dict(state=host.root / 'authority' / 'state.json',
        initialized=host.root / 'authority' / '.initialized',
        receipt=next((host.root / 'receipts').glob('*.json')),
        state_lock=host.root / 'authority' / '.lock',
        receipt_lock=host.root / 'receipts' / '.lock')
    paths[target].chmod(0o644)
    with pytest.raises(PermissionError):
        if target in ('receipt', 'receipt_lock'):
            host.journal.lookup(b)
        else:
            host.state.current_epoch()
    if target in ('state', 'initialized', 'state_lock'):
        assert host.state.revocation(host.sid) is None
        assert host.authority.authorize(b) is False


@pytest.mark.parametrize('target', ['state', 'receipt', 'state_lock', 'receipt_lock'])
def test_existing_files_with_wrong_owner_are_refused(host, target):
    # Model a foreign UID at fstat; never chown any host file.
    from adapters.share_intake import release_authority as ra
    b = binding(host, 'deliver')
    host.journal.begin(b)
    paths = dict(state=host.root / 'authority' / 'state.json',
        receipt=next((host.root / 'receipts').glob('*.json')),
        state_lock=host.root / 'authority' / '.lock',
        receipt_lock=host.root / 'receipts' / '.lock')
    identity = paths[target].stat()
    real_fstat = ra.os.fstat
    def foreign_owner(fd):
        info = real_fstat(fd)
        if (info.st_dev, info.st_ino) == (identity.st_dev, identity.st_ino):
            return SimpleNamespace(st_mode=info.st_mode, st_uid=info.st_uid + 1)
        return info
    with patch.object(ra.os, 'fstat', side_effect=foreign_owner):
        with pytest.raises(PermissionError):
            if target in ('receipt', 'receipt_lock'):
                host.journal.lookup(b)
            else:
                host.state.current_epoch()


def test_rotation_after_context_construction_still_denies_response(host):
    issued = link(host)
    real = host.context(host.store, host.authority)
    def rotate_in_callback(handler):
        result = real(handler)
        host.state.rotate_epoch(reason='restore')
        return result
    assert status(http(host, issued, rotate_in_callback)) == 403


def test_revoke_export_refuses_and_delivery_sends_zero(host):
    export = binding(host, 'export')
    deliver = binding(host, 'deliver')
    file = dict(snapshot_id=host.sid, material_ref=host.meta['material_ref'],
                sha256=host.meta['content_sha256'], size_bytes=len(RAW))
    assert content_export.read_adopted_snapshot_guarded(host.store, file,
        binding=export, authority=host.authority) == RAW
    assert recovery_plan(deliver, receipts=host.journal, authority=host.authority)['action'] == 'ready'
    host.state.revoke(host.sid, reason='owner request')
    with pytest.raises(PermissionError):
        content_export.read_adopted_snapshot_guarded(host.store, file,
            binding=export, authority=host.authority)
    sends = []
    assert complete(host, deliver, sends)['action'] == 'refused'
    assert sends == []


def test_revocation_none_fails_closed_no_cached_decision(host):
    b = binding(host)
    assert host.authority.authorize(b) is True
    with patch.object(host.state, 'revocation', return_value=None):
        assert host.authority.authorize(b) is False
        assert status(http(host)) == 403
    assert host.authority.authorize(b) is True


@pytest.mark.parametrize('fields', [dict(principal='other'), dict(epoch='old'),
    dict(material_ref={'kind': 'wrong'}), dict(material_ref={'kind': 'original',
        'sha256': hashlib.sha256(RAW).hexdigest(), 'selected': 1}),
    dict(content_sha256='0'*64), dict(snapshot_id='si_'+'0'*16)])
def test_binding_mismatch_refuses(host, fields):
    assert host.authority.authorize(binding(host).with_changes(**fields)) is False


@pytest.mark.parametrize('operation', ['publish', 'deliver'])
def test_external_fixed_destination_and_idempotency(host, operation):
    b = binding(host, operation)
    assert host.authority.authorize(b) is True
    assert host.authority.authorize(b.with_changes(destination='unconfigured')) is False
    assert host.authority.authorize(b.with_changes(destination='link')) is False
    # ReleaseBinding normally prevents these; authority also fails closed on malformed input.
    for field, value in (('idempotency_key', ''), ('operation', 'read')):
        malformed = b.with_changes()
        object.__setattr__(malformed, field, value)
        assert host.authority.authorize(malformed) is False
    assert host.authority.authorize(None) is False


def test_export_output_digest_is_caller_pinned(host):
    b = binding(host, 'export', content_sha256='1'*64)
    assert host.authority.authorize(b) is True
    with pytest.raises(PermissionError):
        require_current(host.authority, b, operation='export', content_sha256='2'*64)


def test_expired_snapshot_refuses_even_with_fresh_signature(host):
    host.now += SNAPSHOT_TTL + timedelta(seconds=1)
    assert host.authority.authorize(binding(host)) is False
    assert status(http(host)) == 410


@pytest.mark.parametrize('component', ['meta', 'snapshot', 'store'])
def test_snapshot_metadata_no_follow(host, component):
    b = binding(host)
    snapshot = host.store.root / host.sid
    target = snapshot / 'meta.json' if component == 'meta' else snapshot if component == 'snapshot' else host.store.root
    saved = target.with_name(target.name + '-saved')
    target.rename(saved); target.symlink_to(saved, target_is_directory=component != 'meta')
    assert host.authority.authorize(b) is False


def test_bad_metadata_denies(host):
    b = binding(host)
    issued = link(host)
    meta_file = host.store.root / host.sid / 'meta.json'
    export = binding(host, 'export', content_sha256='1'*64)
    for damage, expected in (('{broken', 404),
            (json.dumps(dict(host.meta, content_sha256='broken')), 403),
            (json.dumps(dict(host.meta, snapshot_id='si_'+'f'*16)), 404)):
        meta_file.write_text(damage)
        assert host.authority.authorize(b) is False
        assert host.authority.authorize(export) is False
        assert status(http(host, issued)) == expected


def test_persistent_epoch_revocation_and_permissions(host):
    first = host.state.current_epoch()
    old_link = link(host)
    host.state.revoke(host.sid, reason='one')
    host.state.revoke(host.sid, reason='two')
    reopened = host.State(host.root / 'authority', principal='owner')
    assert reopened.current_epoch() == first
    assert reopened.revocation(host.sid) is True
    seen = {first}
    for _ in range(3):
        epoch = reopened.rotate_epoch(reason='restore')
        assert epoch not in seen
        seen.add(epoch)
        reopened = host.State(host.root / 'authority', principal='owner')
        assert reopened.current_epoch() == epoch
        assert reopened.revocation(host.sid) is True
    host.state = reopened
    host.authority = host.Authority(reopened, store=host.store, channels={'link': 'chat-fixed'},
                                    clock=lambda: host.now.timestamp())
    assert status(http(host, old_link)) == 403
    for directory in ('authority', 'receipts'):
        root = host.root / directory
        assert stat.S_IMODE(root.stat().st_mode) == 0o700
        for p in root.iterdir():
            assert stat.S_IMODE(p.stat().st_mode) == 0o600


def test_state_corruption_is_unknown_not_false(host):
    # Corrupt regular state files only; a lock file is not authority state.
    for p in (host.root / 'authority').iterdir():
        if p.suffix == '.json': p.write_text('{broken')
    assert host.state.revocation(host.sid) is None
    assert host.authority.authorize(binding_before_corruption(host)) is False
    with pytest.raises(ValueError):
        host.State(host.root / 'authority', principal='owner')
    (host.root / 'authority' / 'state.json').unlink()
    assert host.state.revocation(host.sid) is None
    with pytest.raises(FileExistsError):
        host.State(host.root / 'authority', principal='owner')


def binding_before_corruption(h):
    # Valid binding independent of reading the now broken state.
    from adapters.share_intake.delivery_recovery import ReleaseBinding, snapshot_material
    return ReleaseBinding(material_ref=snapshot_material(h.meta), principal='owner',
        operation='download', epoch='unknown', snapshot_id=h.sid,
        content_sha256=h.meta['content_sha256'])


@pytest.mark.parametrize('port', ['State', 'Journal'])
def test_private_root_symlinks_refused(host, port):
    target = host.root / 'real'; target.mkdir()
    alias = host.root / 'alias'; alias.symlink_to(target, target_is_directory=True)
    with pytest.raises((OSError, ValueError)):
        getattr(host, port)(alias, **({'principal': 'owner'} if port == 'State' else {}))


def test_state_file_symlink_and_unreadable_fail_closed(host):
    state_file = next((host.root / 'authority').glob('*.json'))
    saved = host.root / 'saved-state'; state_file.rename(saved); state_file.symlink_to(saved)
    assert host.state.revocation(host.sid) is None
    with pytest.raises(OSError): host.state.current_epoch()


def test_state_principal_cannot_be_reinterpreted(host):
    with pytest.raises((ValueError, PermissionError)):
        host.State(host.root / 'authority', principal='other')


def test_journal_atomic_begin_and_exact_absence(host):
    b = binding(host, 'deliver')
    assert host.journal.lookup(b) == dict(status='absent', binding=b.to_dict())
    def begin(_):
        try:
            host.Journal(host.root / 'receipts').begin(b)
            return 'won'
        except FileExistsError:
            return 'exists'
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(begin, range(8)))
    assert results.count('won') == 1 and results.count('exists') == 7
    with pytest.raises(FileExistsError): host.journal.begin(b)
    assert host.journal.lookup(b) == dict(status='pending', binding=b.to_dict())


def test_journal_key_is_canonical_without_epoch(host):
    b = binding(host, 'deliver')
    host.journal.begin(b)
    intent = b.to_dict(); intent.pop('epoch')
    key = hashlib.sha256(json.dumps(intent, sort_keys=True, ensure_ascii=False,
        separators=(',', ':'), allow_nan=False).encode()).hexdigest()
    assert (host.root / 'receipts' / (key + '.json')).is_file()
    assert host.journal.lookup(b.with_changes(epoch='new'))['status'] == 'pending'
    with pytest.raises(FileExistsError): host.journal.begin(b.with_changes(epoch='new'))


def test_confirmed_across_epoch_restart_reports_zero_resends(host):
    b = binding(host, 'deliver')
    sends = []
    assert complete(host, b, sends)['action'] == 'ready'
    assert len(sends) == 1
    host.state.rotate_epoch(reason='restore')
    host.journal = host.Journal(host.root / 'receipts')
    fresh = binding(host, 'deliver')
    assert host.journal.lookup(fresh)['binding']['epoch'] == b.epoch
    assert complete(host, fresh, sends)['action'] == 'report_confirmed'
    assert len(sends) == 1


@pytest.mark.parametrize('receipt_id', ['', ' ', None, True, 123])
def test_confirm_needs_nonempty_receipt_id(host, receipt_id):
    b = binding(host, 'deliver'); host.journal.begin(b)
    with pytest.raises(ValueError): host.journal.confirm(b, receipt_id)
    assert host.journal.lookup(b)['status'] == 'pending'


def test_unknown_reconciles_after_restart_and_rotation(host):
    recovered = binding(host, 'deliver').with_changes(idempotency_key='recovered-uncertain')
    host.journal.mark_unknown(recovered, reason='uncertain prior host outcome')
    assert complete(host, recovered, [])['action'] == 'reconcile'
    b = binding(host, 'deliver'); host.journal.begin(b)
    host.journal.mark_unknown(b, reason='transport timeout')
    host.state.rotate_epoch(reason='restore')
    host.journal = host.Journal(host.root / 'receipts')
    sends = []
    assert complete(host, binding(host, 'deliver'), sends)['action'] == 'reconcile'
    assert sends == []


@pytest.mark.parametrize('damage', ['json', 'shape', 'symlink', 'unreadable'])
def test_journal_bad_record_raises_and_reconciles(host, damage):
    b = binding(host, 'deliver'); host.journal.begin(b)
    record = next((host.root / 'receipts').glob('*.json'))
    if damage == 'json': record.write_text('{broken')
    elif damage == 'shape': record.write_text(json.dumps({'status': 'confirmed'}))
    elif damage == 'symlink':
        target = host.root / 'saved-receipt'; record.rename(target); record.symlink_to(target)
    else: record.chmod(0)
    with pytest.raises((OSError, ValueError, KeyError, TypeError)):
        host.journal.lookup(b)
    assert recovery_plan(b, receipts=host.journal, authority=host.authority)['action'] == 'reconcile'


def test_receipt_transport_fields_cannot_override_canonical_identity(host):
    b = binding(host, 'deliver'); host.journal.begin(b)
    with pytest.raises(ValueError): host.journal.confirm(b, 'receipt', status='absent')
    host.journal.confirm(b, 'receipt', message_id='message-123')
    assert host.journal.lookup(b)['message_id'] == 'message-123'
    host.journal.mark_unknown(b, reason='late timeout')
    assert host.journal.lookup(b)['status'] == 'confirmed'
    recovered = b.with_changes(idempotency_key='recovered-confirmed')
    host.journal.confirm(recovered, 'recovered-receipt')
    assert host.journal.lookup(recovered)['status'] == 'confirmed'
