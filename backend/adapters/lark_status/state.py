"""Adapter-owned delivery state and transition detection.

The state file holds the current-card reference, the colours last notified, the last
applied snapshot time, a pending notification whose delivery is unknown, and a short
delivery log. It holds no secrets and no business data, so it lives with the adapter
rather than in Core. One run at a time: the lock serializes refreshes, so an older
snapshot cannot overwrite a newer card.
"""
from __future__ import annotations

import fcntl
import json
import os
from contextlib import contextmanager
from pathlib import Path

MAX_DELIVERIES = 50
SEVERITY = {"green": 0, "yellow": 1, "red": 2}


def empty_state():
    return {"version": 1, "current": None, "last_as_of": None, "notified": None,
            "pending_notification": None, "deliveries": []}


class StateStore:
    def __init__(self, path):
        self.path = Path(path)

    @contextmanager
    def locked(self, *, blocking=True):
        path = _safe_recovery_path(self.path)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(str(path) + '.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'a') as lock:
            import stat
            info = os.fstat(lock.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
                raise ValueError('lark_state_lock_unsafe')
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
            except BlockingIOError as exc:
                raise ValueError('lark_state_writer_active') from exc
            try:
                yield
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    def load(self):
        try:
            return json.loads(_safe_recovery_path(self.path).read_text(encoding="utf-8"),
                              object_pairs_hook=_unique_object)
        except FileNotFoundError:
            return empty_state()

    def save(self, state):
        import tempfile
        if RECOVERY_MARKER not in state:
            state["deliveries"] = state["deliveries"][-MAX_DELIVERIES:]
        else:
            older = state['deliveries'][:-MAX_DELIVERIES]
            unresolved = [r for r in older if not isinstance(r,dict)
                          or r.get('outcome') not in ('ok','rejected')]
            state['deliveries'] = unresolved + state['deliveries'][-MAX_DELIVERIES:]
        path = _safe_recovery_path(self.path)
        fd, tmp = tempfile.mkstemp(prefix=path.name+'.tmp-', dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(state, f, ensure_ascii=False, indent=1, allow_nan=False)
                f.flush()
                os.fchmod(f.fileno(), 0o640)
                os.fsync(f.fileno())
            # Keep the parent FD open across rename and its durability barrier.
            # Any failure propagates to callers before a checkpoint can permit send.
            parent_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.replace(tmp, path)
                os.fsync(parent_fd)
            finally:
                os.close(parent_fd)
        finally:
            if os.path.exists(tmp): os.unlink(tmp)

    def restore_receipt(self, state):
        return _restore_receipt(self, state)

    def current_recovery_host(self, state):
        return _current_recovery_host(self, state)

    def recovery_check(self, state, chat_id, now, *, kind, lark=None, observe=False):
        return _recovery_check(self, state, chat_id, now, kind=kind, lark=lark, observe=observe)


def is_older(as_of, last_as_of):
    """True when ``as_of`` is not newer than the snapshot already applied (fixed-width
    UTC ISO strings from Core compare correctly as text)."""
    return last_as_of is not None and as_of is not None and as_of <= last_as_of


def detect_transitions(notified, items):
    """Compare the colours last notified with the current notifiable items.

    Returns (transitions, colours). ``notified`` None means no baseline yet: record the
    colours without notifying, since the first current card already shows them.
    Grey (planned/disabled/no probe) never notifies in either direction, and an item that
    was grey is compared as if it had no previous colour.
    """
    colours = {i["key"]: i["color"] for i in items}
    if notified is None:
        return [], colours
    transitions = []
    for item in items:
        before, after = notified.get(item["key"]), item["color"]
        if after not in SEVERITY or before == after:
            continue
        if before not in SEVERITY:
            before = "green" if after != "green" else None  # first sighting of a problem counts
            if before is None:
                continue
        if SEVERITY[after] > SEVERITY[before]:
            kind = "degraded"
        elif after == "green":
            kind = "recovered"
        else:
            continue  # red -> yellow: still a problem, the current card shows it
        transitions.append({"key": item["key"], "label": item["label"], "from": before,
                            "to": after, "kind": kind, "reason": item.get("reason")})
    return transitions, colours


# Recovery authority lives in a host-owned receipt, never in a restored grant.
# Cooperative host/operator trust only; not isolation from hostile same-UID code.
RECOVERY_MARKER = '_recovery_restore'
RECOVERY_RECEIPT = 'recovery-restore.json'


def _safe_recovery_path(path):
    path = Path(path).absolute()
    if os.sys.platform == 'darwin' and path.parts[:2] == ('/', 'tmp'):
        path = Path('/private/tmp').joinpath(*path.parts[2:])
    if os.sys.platform == 'darwin' and path.parts[:2] == ('/', 'var'):
        import stat
        # Native TMPDIR uses this exact OS alias. Do not resolve other symlinks.
        try:
            alias = os.lstat('/var')
            if (not stat.S_ISLNK(alias.st_mode) or alias.st_uid != 0
                    or os.readlink('/var') != 'private/var'):
                raise ValueError('recovery_path_unsafe')
        except OSError as exc:
            raise ValueError('recovery_path_unsafe') from exc
        path = Path('/private/var').joinpath(*path.parts[2:])
    if '..' in path.parts or any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError('recovery_path_unsafe')
    return path


def _unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError('recovery_duplicate_key')
        obj[key] = value
    return obj


def recovery_digest(value):
    import hashlib
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
        allow_nan=False, separators=(',', ':')).encode()).hexdigest()


def private_json(path):
    """Read only an explicitly supplied private host file, without ambient config."""
    import hashlib
    import stat
    if not Path(path).is_absolute():
        raise ValueError('recovery_absolute_host_path_required')
    path = _safe_recovery_path(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o077 or info.st_size > 1024*1024):
            raise ValueError('recovery_host_file_unsafe')
        raw = stream.read(1024*1024+1)
        after = os.fstat(stream.fileno())
        current = path.stat()
        stamp = lambda i: (i.st_dev,i.st_ino,i.st_mtime_ns,i.st_size)
        if len(raw)>1024*1024 or stamp(info)!=stamp(after) or stamp(info)!=stamp(current):
            raise ValueError('recovery_host_revision_conflict')
    value = json.loads(raw, object_pairs_hook=_unique_object)
    if not isinstance(value, dict):
        raise ValueError('recovery_host_document_invalid')
    return value, hashlib.sha256(raw).hexdigest()


def write_recovery_json(path, value, *, expected=None):
    """Atomic host receipt write; CAS under the same actual StateStore lock."""
    import tempfile
    path = _safe_recovery_path(path)
    if expected is None:
        if path.exists():
            raise ValueError('recovery_receipt_exists')
    elif private_json(path)[1] != expected:
        raise ValueError('recovery_receipt_revision_conflict')
    raw = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True).encode('utf-8')
    fd, tmp = tempfile.mkstemp(prefix='.recovery-', dir=path.parent)
    published = False
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(raw)
            stream.flush(); os.fsync(stream.fileno())
            info = os.fstat(stream.fileno())
            identity = info.st_dev, info.st_ino
        if expected is None:
            os.link(tmp, path, follow_symlinks=False)  # Exclusive first publication.
        else:
            if private_json(path)[1] != expected:
                raise ValueError('recovery_receipt_revision_conflict')
            os.replace(tmp, path)
        published = True
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try: os.fsync(directory)
        finally: os.close(directory)
    except (OSError,ValueError,RuntimeError) as exc:
        if published:
            import hashlib
            # Failed publication must not silently activate new authority. CAS
            # invalidate ONLY this exact new inode/bytes, never a concurrent receipt.
            try:
                current = path.lstat()
                ours = ((current.st_dev,current.st_ino)==identity
                        and private_json(path)[1]==hashlib.sha256(raw).hexdigest())
                if ours:
                    path.unlink()
                    raise ValueError('recovery_receipt_invalidated') from exc
            except (OSError,TypeError):
                pass
            raise ValueError('recovery_receipt_publication_uncertain') from exc
        raise
    finally:
        if os.path.exists(tmp): os.unlink(tmp)


def current_host_config(path):
    """Finite fresh host declaration + credential SOURCE, not snapshotted authority."""
    config, stamp = private_json(path)
    if (set(config) != {'version','enabled','owner_ref','chat_id','state_path','domain','credential_file'}
            or type(config['version']) is not int or config['version'] != 1
            or config['enabled'] is not True or config['domain'] not in ('lark','feishu')
            or not all(isinstance(config[k],str) and config[k].strip()==config[k] and config[k]
                       and not any(ord(c)<32 for c in config[k])
                       for k in ('owner_ref','chat_id','state_path','credential_file'))):
        raise ValueError('recovery_current_config_unavailable_or_revoked')
    for key in ('state_path','credential_file'):
        if not Path(config[key]).is_absolute():
            raise ValueError('recovery_current_config_invalid')
        config[key] = str(_safe_recovery_path(config[key]))
    credentials, credential_stamp = private_json(config['credential_file'])
    if (set(credentials) != {'app_id','app_secret'} or not all(
            isinstance(v,str) and v.strip() and v==v.strip() for v in credentials.values())):
        raise ValueError('recovery_credential_source_unavailable')
    return config, credentials, stamp, credential_stamp


def _aware(value):
    from datetime import datetime
    if not isinstance(value,str): raise ValueError('recovery_time_invalid')
    result = datetime.fromisoformat(value)
    if result.utcoffset() is None: raise ValueError('recovery_time_invalid')
    return result


def protected_state(state):
    # Old receipts retain their exact field set. New intent rows join the same
    # frozen-state contract, including detection of their deletion or addition.
    fields = ('current', 'pending_notification', 'notified', 'last_as_of')
    if 'pending_current' in state:
        fields += ('pending_current',)
    return dict(fields={key:dict(present=key in state,digest=recovery_digest(state.get(key)))
                        for key in fields},
                briefs={key:recovery_digest(value) for key,value in state.get('briefs',{}).items()},
                brief_tests={key:recovery_digest(value) for key,value in state.get('brief_tests',{}).items()})


def _restore_receipt(self, state):
    path = _safe_recovery_path(self.path).parent.parent/RECOVERY_RECEIPT
    marker = state.get(RECOVERY_MARKER)
    if marker is None and not path.exists(): return None
    if (not isinstance(marker,dict) or set(marker)!= {'version','id'}
            or type(marker['version']) is not int or marker['version']!=1):
        raise ValueError('recovery_guard_missing_or_corrupt')
    receipt, stamp = private_json(path)
    required = {'version','scope','id','state_path','owner_ref','chat_id','restored_at',
                'not_before_date','source_state_sha256','protected','authority','last_observed_at'}
    import re
    if (set(receipt)!=required or type(receipt['version']) is not int or receipt['version']!=1 or receipt['scope']!='core_lark'
            or receipt['id']!=marker['id'] or not isinstance(receipt['id'],str)
            or not re.fullmatch('[0-9a-f]{32}',receipt['id'])
            or receipt['state_path']!=str(_safe_recovery_path(self.path))
            or not isinstance(receipt['source_state_sha256'],str)
            or not re.fullmatch('[0-9a-f]{64}',receipt['source_state_sha256'])):
        raise ValueError('recovery_guard_missing_or_corrupt')
    _aware(receipt['restored_at']); _aware(receipt['last_observed_at'])
    from datetime import date
    date.fromisoformat(receipt['not_before_date'])
    protected = receipt['protected']
    current = protected_state(state)
    if (protected['fields']!=current['fields'] or any(current[group].get(key)!=digest
            for group in ('briefs','brief_tests') for key,digest in protected[group].items())):
        raise ValueError('recovery_frozen_state_modified')
    return path, receipt, stamp


def _current_recovery_host(self, state):
    found = self.restore_receipt(state)
    if found is None: return None
    _, receipt, _ = found
    authority = receipt['authority']
    if not isinstance(authority,dict) or set(authority)!= {'config_path','config_sha256','credential_sha256','authorized_at'}:
        raise ValueError('recovery_new_brief_not_authorized')
    config, credentials, config_sha, credential_sha = current_host_config(authority['config_path'])
    if (config_sha!=authority['config_sha256'] or credential_sha!=authority['credential_sha256']
            or config['owner_ref']!=receipt['owner_ref'] or config['chat_id']!=receipt['chat_id']
            or config['state_path']!=receipt['state_path']):
        raise ValueError('recovery_current_authority_changed')
    _aware(authority['authorized_at'])
    return config, credentials


def _recovery_check(self, state, chat_id, now, *, kind, lark=None, observe=False):
    """Before RPC/effects, enforce real restored-state quarantine. No network here."""
    from datetime import timedelta, timezone
    try:
        found = self.restore_receipt(state)
        if found is None: return None  # Ordinary never-restored compatibility.
        path, receipt, stamp = found
        if kind != 'brief': return 'recovery_old_effects_unresolved'
        config, credentials = self.current_recovery_host(state)
        if chat_id!=config['chat_id']: return 'recovery_target_changed'
        if (not hasattr(now,'utcoffset') or now.utcoffset() is None
                or now < _aware(receipt['last_observed_at'])
                or now < _aware(receipt['authority']['authorized_at'])):
            return 'recovery_clock_rollback'
        date = now.astimezone(timezone(timedelta(hours=8))).date().isoformat()
        if (date<=receipt['not_before_date'] or any(key.split(':')[0]==date
                for key in receipt['protected']['briefs'])):
            return 'recovery_old_daily_identity_unresolved'
        if lark is not None:
            from .lark import BASE_URLS
            if (getattr(lark,'_app_id',None)!=credentials['app_id']
                    or getattr(lark,'_app_secret',None)!=credentials['app_secret']
                    or getattr(lark,'base_url',None)!=BASE_URLS[config['domain']]):
                return 'recovery_credential_binding_changed'
        if observe:
            receipt['last_observed_at']=now.isoformat()
            write_recovery_json(path,receipt,expected=stamp)
        return None
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError):
        return 'recovery_guard_or_current_authority_unavailable'
