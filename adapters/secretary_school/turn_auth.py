"""Short lived, tool/payload/event-bound capabilities, never ambient identity.

Same-UID code can steal the gateway key: this is IPC binding, not a sandbox
against arbitrary code already executing as the school account.
"""
import hashlib
import hmac
import json
import os
from pathlib import Path
import stat
import threading
import time
from uuid import uuid4

TTL = 300
MAX_UPLOAD = 4 * 1024 * 1024


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()


def load_key(path):
    path = Path(path)
    # Never follow the final link or accept a writable key shared with a group.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600 or info.st_uid != os.geteuid():
            raise ValueError('private_turn_key_required')
        key = stream.read(65)
    if len(key) != 32:
        raise ValueError('turn_key_must_be_32_raw_bytes')
    for node in path.absolute().parents:
        info = node.lstat()
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode) or (
                info.st_mode & 0o022 and not info.st_mode & stat.S_ISVTX):
            raise ValueError('turn_key_ancestry_unsafe')
    return key


class TurnSigner:
    def __init__(self, key, *, owner, chat, clock=time.time, profile='secretary-school'):
        # Explicit trusted-host opt-in; omitted profile preserves the school gate.
        if (not isinstance(key, bytes) or len(key) != 32 or not owner or not chat or
                type(profile) is not str or not profile.strip() or profile != profile.strip()):
            raise ValueError('turn_binding_required')
        self.key, self.owner, self.chat, self.clock = key, owner, chat, clock
        self.profile = profile

    def check_event(self, event):
        if (not isinstance(event, dict) or set(event)-{'sender','chat','profile','event_id','text','upload'} or
            event.get('sender') != self.owner or event.get('chat') != self.chat or
            event.get('profile') != self.profile or not isinstance(event.get('event_id'),str) or
            not 0 < len(event['event_id']) <= 256 or not isinstance(event.get('text'),str) or len(event['text']) > 24000):
            raise ValueError('untrusted_school_turn')
        upload=event.get('upload')
        if upload is not None and (not isinstance(upload,dict) or set(upload)!={'suffix','content_b64'} or
                upload['suffix'] not in ('.pdf','.epub') or not isinstance(upload['content_b64'],str) or
                len(upload['content_b64']) > 4*((MAX_UPLOAD+2)//3)):
            raise ValueError('invalid_bound_upload')

    def issue(self, event, tool, args):
        self.check_event(event)
        now=int(self.clock())
        claims=dict(v=1, nonce=uuid4().hex, issued=now, expires=now+TTL, event=event,
                    tool=tool, arguments_hash=hashlib.sha256(canonical(args)).hexdigest())
        return {'claims':claims,'mac':hmac.new(self.key,canonical(claims),hashlib.sha256).hexdigest()}


class TurnVerifier(TurnSigner):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._seen={}; self._lock=threading.Lock()

    def verify(self, credential, tool, args, *, consume=True):
        try:
            if not isinstance(credential,dict) or set(credential)!={'claims','mac'}:
                raise ValueError()
            claims=credential['claims']
            if set(claims)!={'v','nonce','issued','expires','event','tool','arguments_hash'}:
                raise ValueError()
            expected=hmac.new(self.key,canonical(claims),hashlib.sha256).hexdigest()
            if not isinstance(credential['mac'],str) or not hmac.compare_digest(expected,credential['mac']):
                raise ValueError()
            now=self.clock()
            if (claims['v']!=1 or type(claims['issued']) is not int or type(claims['expires']) is not int or
                    not claims['issued'] <= now < claims['expires'] or claims['expires']-claims['issued']!=TTL or
                    not isinstance(claims['nonce'],str) or len(claims['nonce'])!=32 or
                    tool!=claims['tool'] or claims['arguments_hash']!=hashlib.sha256(canonical(args)).hexdigest()):
                raise ValueError()
            self.check_event(claims['event'])
            if consume:
                with self._lock:
                    self._seen={n:e for n,e in self._seen.items() if e>now}
                    if claims['nonce'] in self._seen or len(self._seen)>=4096:
                        raise ValueError()
                    self._seen[claims['nonce']]=claims['expires']
            return claims['event']
        except (ValueError,TypeError,KeyError,OverflowError) as exc:
            raise ValueError('invalid_school_credential') from exc
