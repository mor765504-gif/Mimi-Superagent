"""Core notification delivery lease; trusted port is supplied by the host.

The lock file is shared with authority mutators. SCM_RIGHTS transfers the
locked open-file description to the gateway, retaining the lock on Core death.
The port must re-read current session, source, channel and policy under lock.
"""
import fcntl
import os
import stat
import threading
from contextlib import contextmanager
from datetime import datetime, timezone

_ACK_ONLY_TEXTS = frozenset({
    '收到', '收到。', '收到!', '收到！', '已收到', '已收到。', '已收到！',
    '好的，收到', '好的,收到', '好的收到', '收到，正在处理', '收到，处理中',
    'ack', 'ack_only', 'received',
})


def classify_delivery_body(content, delivery_kind=None):
    """Classify outbound notification content into empty, ack, or final."""
    if not isinstance(content, str) or not content.strip():
        return 'empty'
    explicit = str(delivery_kind).strip().lower() if delivery_kind is not None else ''
    if explicit in ('ack', 'ack_only', 'progress'):
        return 'ack'
    if ' '.join(content.strip().split()).lower() in _ACK_ONLY_TEXTS:
        return 'ack'
    return 'final'


class NotificationFence:
    def __init__(self, path):
        self.path = os.fspath(path)
        self._local = threading.local()
        self._identity = None

    def acquire(self):
        flags = os.O_RDWR | os.O_NOFOLLOW
        if self._identity is None:
            flags |= os.O_CREAT
        fd = os.open(self.path, flags, 0o600)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or st.st_mode & 0o077:
                raise PermissionError('notification_fence_unsafe')
            identity = (st.st_dev, st.st_ino)
            if self._identity is not None and self._identity != identity:
                raise PermissionError('notification_fence_changed')
            fcntl.flock(fd, fcntl.LOCK_EX)
            current = os.lstat(self.path)
            if (current.st_dev, current.st_ino) != identity or not stat.S_ISREG(current.st_mode):
                raise PermissionError('notification_fence_changed')
            self._identity = identity
            return fd
        except BaseException:
            os.close(fd)
            raise

    @contextmanager
    def hold(self):
        # Nested host checks on this same instance share one open-file
        # description. A separate flock open here would deadlock its own lease.
        held = getattr(self._local, 'fd', None)
        if held is not None:
            yield held
            return
        fd = self.acquire()
        self._local.fd = fd
        self._local.token = object()
        try:
            yield fd
        finally:
            del self._local.token
            del self._local.fd
            os.close(fd)

    @contextmanager
    def mutation(self):
        with self.hold():
            yield


class NotificationDelivery:
    def __init__(self, store, fence, port):
        self.store, self.fence, self.port = store, fence, port

    @contextmanager
    def lease(self, args):
        if not callable(self.port):
            raise RuntimeError('notification_delivery_unconfigured')
        if (set(args) != {'outbox_id', 'message'} or not isinstance(args['outbox_id'], str)
                or not args['outbox_id'] or not isinstance(args['message'], dict)):
            raise ValueError('invalid_notification_delivery_request')
        with self.fence.hold() as fd:
            with self.store._lock:
                cur = self.store.conn.execute('SELECT * FROM ui26_notifications WHERE outbox_id=?', (args['outbox_id'],))
                value = cur.fetchone()
                row = dict(zip((d[0] for d in cur.description), value)) if value else None
            message = args['message']
            if (row is None or message.get('id') != row['outbox_id'] or
                    message.get('to') != row['target'] or message.get('dedupe_key') != row['outbox_key'] or
                    message.get('source') != row['source'] or message.get('kind') != 'markdown'):
                raise PermissionError('notification_intent_changed')
            body = message.get('body')
            content = body.get('content') if isinstance(body, dict) else None
            delivery_class = classify_delivery_body(content, message.get('delivery_kind'))
            if delivery_class == 'empty':
                raise ValueError('notification_body_empty')
            if delivery_class != 'final':
                raise PermissionError('notification_ack_not_final')
            # The trusted port derives identity and C-A from current host state;
            # it must validate the source/body and binding before returning.
            with self.port(row, message) as decision:
                request, response = decision
                from deploy.hermes.plugins.wecom_outbox.consumer import notification_allow
                if (not notification_allow(args['outbox_id'], request, response) or
                        request['principal']['id'] != row['principal']):
                    raise PermissionError('notification_authority_denied')
                yield fd, {'request': request, 'response': response, 'delivery_kind': 'final'}


class NativeNotificationPort:
    """Host-only composition; pending I-D binding table is never synthesized.

    identity_for is a trusted current host resolver (not socket/model input).
    The service retains its actual source and channel readers. The real Policy
    must be installed; an absent binding table or policy fails closed.
    """
    def __init__(self, store, fence, bindings, service, identity_for):
        if (bindings.fence is not fence or service.store is not store or
                not callable(identity_for)):
            raise ValueError('native_notification_host_mismatch')
        self.store, self.fence, self.bindings = store, fence, bindings
        self.service, self.identity_for = service, identity_for

    @contextmanager
    def __call__(self, row, message):
        from deploy.mimi_cli.enterprise_binding import CurrentPolicyProjection
        from adapters.notify.ui26_notifications import NotificationDeliveryAuthority
        try:
            from assisthub_core.enterprise_auth.policy import Policy
            with self.store._lock:
                binding = self.store.conn.execute(
                    'SELECT selector,customer,principal,session,generation FROM ui26_notification_native_bindings WHERE outbox_id=?',
                    (row['outbox_id'],)).fetchone()
        except Exception as exc:
            raise PermissionError('notification_native_binding_unavailable') from exc
        if binding is None:
            raise PermissionError('notification_native_binding_unavailable')
        selector, customer, principal, session, generation = binding
        if principal != row['principal']:
            raise PermissionError('notification_native_owner_changed')
        with self.bindings.session_context(selector) as context:
            if context is None:
                raise PermissionError('notification_native_source_unavailable')
            source, current = context
            if (current.customer, current.principal, current.session, current.generation) != (customer, principal, session, generation):
                raise PermissionError('notification_native_binding_changed')
            if source.native_profile() != row['profile']:
                raise PermissionError('notification_native_profile_changed')
            identity = self.identity_for(current, row)
            request = {'version':'c-a/1.0', 'customer':{'id':customer},
                       'principal':{'id':principal}, 'object':{'kind':'notification','id':row['outbox_id']},
                       'action':'notification.send'}
            NotificationDeliveryAuthority(self.service, None)._check(row['outbox_id'], message, identity, request,
                                                                     require_reserved_digest=True)
            check = CurrentPolicyProjection(source, current, Policy, lambda: datetime.now(timezone.utc))
            if not check('notification', row['outbox_id'], 'notification.send'):
                raise PermissionError('notification_policy_denied')
            yield request, {'version':'c-a/1.0', 'request':request, 'outcome':'allow', 'reason':None}
