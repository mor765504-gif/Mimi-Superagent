"""Frozen B13 ports, test-only; these are never production release grants."""
import json
from adapters.share_intake.delivery_recovery import ReleaseBinding, snapshot_material


class FakeShareAuthority:
    def __init__(self, allowed=True, epoch='e1', principal='owner'):
        self.allowed, self.epoch, self.principal, self.calls = allowed, epoch, principal, []

    def authorize(self, binding):
        self.calls.append(binding)
        return self.allowed is True and binding.epoch == self.epoch

    def binding_for(self, snapshot_id, *, operation, content_sha256=None, destination=None, idempotency_key=None):
        return ReleaseBinding(material_ref={'kind': 'snapshot', 'snapshot_id': snapshot_id},
            principal=self.principal, operation=operation, epoch=self.epoch, snapshot_id=snapshot_id,
            content_sha256=content_sha256 or '0'*64, destination=destination, idempotency_key=idempotency_key)


class StoreShareAuthority(FakeShareAuthority):
    """Test adapter resolves exact store identities and simulates revocation."""
    def __init__(self, store, **kwargs):
        super().__init__(**kwargs)
        self.store, self.revocation, self.binding_epoch = store, False, None
        self.bindings = []

    def binding_for(self, snapshot_id, *, operation, content_sha256=None, destination=None, idempotency_key=None):
        meta = self.store.read_json(snapshot_id, 'meta.json')
        binding = super().binding_for(snapshot_id, operation=operation,
            content_sha256=content_sha256 or meta['content_sha256'], destination=destination,
            idempotency_key=idempotency_key).with_changes(material_ref=snapshot_material(meta),
                                                        epoch=self.binding_epoch or self.epoch)
        self.bindings.append(binding)
        return binding

    def authorize(self, binding):
        return super().authorize(binding) and self.revocation is False


class FakeReceipts:
    def __init__(self):
        self.rows, self.sends, self.events = {}, 0, []

    def _k(self, b):
        d = b.to_dict(); d.pop('epoch')
        return json.dumps(d, sort_keys=True)

    def lookup(self, b):
        self.events.append('lookup')
        return self.rows.get(self._k(b), {'status': 'absent', 'binding': b.to_dict()})

    def begin(self, b):
        self.events.append('begin')
        if self._k(b) in self.rows:
            raise FileExistsError
        self.rows[self._k(b)] = {'status': 'pending', 'binding': b.to_dict()}

    def confirm(self, b, receipt_id, **transport):
        self.events.append('confirm')
        self.rows[self._k(b)] = {'status': 'confirmed', 'binding': b.to_dict(),
                                'receipt_id': receipt_id, **transport}

    def mark_unknown(self, b, *, reason):
        self.events.append('mark_unknown')
        self.rows[self._k(b)] = {'status': 'unknown', 'binding': b.to_dict(), 'reason': reason}


def fake_download_context(authority):
    return lambda handler: (authority.binding_for(handler.snapshot_id, operation='download'), authority)


def fake_http_download_context(authority):
    # Synthetic host only: the URL locates a snapshot, and the fake still gates it.
    from types import SimpleNamespace
    from urllib.parse import urlsplit
    def context(handler):
        sid = urlsplit(handler.path).path.rsplit('/', 1)[-1]
        return fake_download_context(authority)(SimpleNamespace(snapshot_id=sid))
    return context
