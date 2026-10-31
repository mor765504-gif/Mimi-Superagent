"""Private SCH adapter candidate. Requires trusted source, identity, and mutation wiring.

No new authority store: reserved IDs and unknown outcomes belong to the existing
NotificationService. This is NOT a production host installation.
"""
import base64
import json
from datetime import timedelta, timezone
from adapters.notify.ui26_notifications import NotificationError, scope
from assisthub_core import schedule_reminders as sch

PREFIX = 'sch-reminder-v1:'

def ref_for(event_id, version, reminder_key=None):
    fields = [event_id, version] if reminder_key is None else [event_id, version, reminder_key]
    raw = json.dumps(fields, ensure_ascii=True, separators=(',', ':')).encode('ascii')
    return {'content_id': PREFIX + base64.urlsafe_b64encode(raw).decode('ascii').rstrip('=')}

def decode_ref(ref):
    if not isinstance(ref, dict) or set(ref) != {'content_id'} or not isinstance(ref['content_id'], str) or not ref['content_id'].startswith(PREFIX):
        return None
    encoded = ref['content_id'][len(PREFIX):]
    try:
        raw = base64.b64decode(encoded + '=' * (-len(encoded) % 4), altchars=b'-_', validate=True)
        value = json.loads(raw)
        if (not isinstance(value, list) or len(value) not in (2, 3) or not isinstance(value[0], str) or not value[0]
                or type(value[1]) is not int or value[1] < 1 or
                (len(value) == 3 and (not isinstance(value[2], str) or len(value[2]) != 73 or
                 not value[2].startswith('schedule:') or any(c not in '0123456789abcdef' for c in value[2][9:])))
                or ref_for(*value) != ref):
            raise ValueError('invalid')
        return value
    except (ValueError, TypeError, UnicodeError):
        raise NotificationError('invalid_schedule_reference', 400) from None

class ScheduleSources:
    """Trusted host resolver extension; require current event visibility callback."""
    def __init__(self, store, fallback, can_read):
        if not callable(can_read): raise ValueError('trusted_event_reader_required')
        self.store, self.fallback, self.can_read = store, fallback, can_read
    def resolve(self, identity, ref):
        pair = decode_ref(ref)
        if pair is None:
            return self.fallback.resolve(identity, ref)
        eid, version = pair[:2]
        with self.store._lock:
            row = self.store.conn.execute('SELECT version,status,starts_at,title FROM events WHERE event_id=?', (eid,)).fetchone()
            admission = (self.store.conn.execute('SELECT event_id,event_version,channel FROM schedule_native_admissions WHERE reminder_key=?', (pair[2],)).fetchone()
                         if len(pair) == 3 else None)
        if not row or row[0] != version or row[1] != 'confirmed' or not self.can_read(identity, eid):
            raise NotificationError('schedule_source_not_current', 403)
        if len(pair) == 3:
            if admission is None or admission['event_id'] != eid or admission['event_version'] != version:
                raise NotificationError('schedule_reference_not_current', 403)
            return self.render(identity, eid, version, row, pair[2], admission['channel'])
        # Existing 2-field source references retain their original rendering;
        # protected reservations created by this version always carry the key.
        return self.render(identity, eid, version, row)
    def render(self, identity, eid, version, row, reminder_key=None, channel=None):
        title = row[3]
        if not isinstance(title, str): raise NotificationError('invalid_schedule_title')
        if reminder_key is not None:
            content = sch._outgoing_body(title, sch._instant(row[2]), reminder_key, channel)
            return {'title': content[:120], 'content': content}
        prefix = '日程提醒：'; suffix = '（' + sch._instant(row[2]).isoformat() + '）'
        marker = '…（标题已截断；日程引用：' + eid + '）'
        if len(prefix + marker + suffix) > 4000: raise NotificationError('invalid_schedule_reference')
        content = prefix + title + suffix
        if len(content) > 4000:
            content = prefix + title[:4000-len(prefix)-len(marker)-len(suffix)] + marker + suffix
        return {'title': content[:120], 'content': content}

class ScheduleProducer:
    """Existing Core notification reservation/publisher; never ordinary outbox."""
    def __init__(self, store, service):
        if service.store is not store or not isinstance(service.sources, ScheduleSources):
            raise ValueError('trusted_schedule_service_required')
        if getattr(store, 'notification_fence', None) is None:
            raise ValueError('notification_fence_required')
        self.store, self.service = store, service
    def dispatch(self, payload, now, identity, channel_id, native_binding, quiet_hours=None, *, schedule_claim=None):
        if now.tzinfo is None or now.utcoffset() is None: raise ValueError('now must include offset')
        key = sch.reminder_key(payload['event_id'], payload['version'], payload['advance_seconds'], payload['channel'])
        if payload.get('key') != key: raise ValueError('reminder key mismatch')
        if native_binding is None or schedule_claim is None: raise PermissionError('schedule_admission_required')
        with self.store.notification_fence.hold():
            with self.store._lock:
                row=self.store.conn.execute('SELECT version,status,starts_at,ends_at FROM events WHERE event_id=?',(payload['event_id'],)).fetchone()
            if row is None or row[0] != payload['version']: return {'status':'stale'}
            if row[1] != 'confirmed': return {'status':'inactive'}
            current=now.astimezone(timezone.utc)
            if current < sch._instant(row[2])-timedelta(seconds=payload['advance_seconds']): return {'status':'not_due'}
            if current >= sch._instant(row[3]): return {'status':'expired'}
            if sch._quiet(now, quiet_hours): return {'status':'quiet'}
            channel=self.service.bindings.resolve(identity, channel_id)
            if channel['to'] != payload['channel']: raise NotificationError('schedule_channel_mismatch',403)
            result=self.service.submit(identity, {'reference':ref_for(payload['event_id'], payload['version'], key),
                'channel_id':channel_id, 'dedupe_key':key, 'action':'notify'}, native_binding=native_binding,
                schedule_claim=(schedule_claim[0],schedule_claim[1],payload))
            return {'status':'existing' if result['replayed'] else 'enqueued', 'item':result['item']}

class ScheduleHost:
    """Host-only port; resolve identity and channel while holding native context.

    selector is a host-owned scheduler binding, never a model-provided owner or
    allow decision. The real host must supply current readers and route only
    authenticated scheduler work here; this adapter does not create grants.
    """
    def __init__(self, producer, bindings, identity_for, channel_for, delivery=None):
        if (bindings.fence is not producer.store.notification_fence or
                not callable(identity_for) or not callable(channel_for)):
            raise ValueError('trusted_schedule_host_required')
        self.producer,self.bindings,self.identity_for,self.channel_for=producer,bindings,identity_for,channel_for
        self.delivery=delivery

    def dispatch(self, selector, payload, now, quiet_hours=None, *, schedule_claim=None):
        if schedule_claim is None: raise PermissionError('schedule_admission_required')
        from assisthub_core.notification_delivery import NativeNotificationPort
        port=getattr(self.delivery,'port',None)
        if (type(port) is not NativeNotificationPort or port.service is not self.producer.service
                or port.store is not self.producer.store or port.bindings is not self.bindings
                or port.fence is not self.producer.store.notification_fence):
            raise NotificationError('native_notification_delivery_unconfigured',503)
        with self.bindings.session_context(selector) as current:
            if current is None: raise NotificationError('native_source_unavailable',403)
            source,binding=current
            projection=source.current()
            identity=self.identity_for(selector)
            principal,profile=scope(identity)
            if (projection is None or projection.binding != binding or
                    binding.principal != principal or source.native_profile() != profile or
                    getattr(projection.authority,'active',None) is not True or
                    getattr(projection.authority,'principal',None) != principal):
                raise NotificationError('native_authority_unavailable',403)
            channel_id=self.channel_for(binding,payload)
            captured=(selector,binding.customer,binding.principal,binding.session,binding.generation)
            return self.producer.dispatch(payload,now,identity,channel_id,captured,quiet_hours,schedule_claim=schedule_claim)
