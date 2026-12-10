"""Owner-loop composition of an existing C-B browser, without browser creation."""
import asyncio
import base64
from concurrent.futures import TimeoutError as FutureTimeout
from copy import deepcopy
import hashlib
import inspect
import json
import math
import struct
import threading
import time
from types import MappingProxyType
import uuid
import zlib
from urllib.parse import urlsplit

from assisthub_core import enterprise_contracts as cb
from .engine import (
    BoundBrowserSession,
    BrowserEnvironmentBinding,
    EnvironmentTransportError,
    validate_environment_binding,
)
from .selkies_stream import (
    PointerTelemetryTracker, SelkiesStreamManager, SelkiesTransportError,
    build_browser_pointer_batch,
)
from .selkies_webrtc import SelkiesWebRTCBroker
from .takeover import AtomicSessionAuthority, HandoffCoordinator, redact_sensitive_data
from .perception import PerceptionSnapshot, redact_sensitive_element


class BrowserHostError(Exception):
    def __init__(self, status, code):
        self.status, self.code = status, code
        super().__init__(code)


def _error(status, code):
    return BrowserHostError(status, code)


def _text(value):
    return type(value) is str and bool(value) and value == value.strip() and len(value) <= 256 and '\x00' not in value


class BrowserHostService:
    """Trusted registrations and all browser effects live on a single owner loop."""
    def __init__(self, loop, authorizer, *, clock=time.monotonic, timeout=30,
                 reconcile_verifier=None, handoffs=None, streams=None):
        if not isinstance(loop, asyncio.AbstractEventLoop) or not loop.is_running() or loop.is_closed():
            raise ValueError('running_owner_loop_required')
        if not callable(authorizer) or not callable(clock) or type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError('invalid_host_configuration')
        if reconcile_verifier is not None and not callable(reconcile_verifier):
            raise ValueError('invalid_reconcile_verifier')
        if handoffs is not None and not isinstance(handoffs, HandoffCoordinator):
            raise ValueError('invalid_handoff_coordinator')
        self.loop, self.authorizer, self.clock, self.timeout = loop, authorizer, clock, timeout
        self.reconcile_verifier = reconcile_verifier
        self.handoffs = handoffs if handoffs is not None else HandoffCoordinator()
        self.payment_handoff_event_sink = None
        self.streams = streams if streams is not None else SelkiesStreamManager()
        self.webrtc = SelkiesWebRTCBroker(self)
        self._bindings, self._handles = {}, {}
        self._closed = False
        self._uncertain = threading.Event()
        self._shutdown_task = None
        self._shutdown_cancelled = False

    def _owner_loop(self):
        try:
            return asyncio.get_running_loop() is self.loop
        except RuntimeError:
            return False

    async def register(self, *, principal, profile, session_id, reference, bound, authority, viewport, close_callback, environment=None):
        if not self._owner_loop():raise RuntimeError('owner_loop_required')
        if self._closed or not all(_text(x) for x in (principal, profile, session_id)) or not callable(close_callback):
            raise ValueError('invalid_registration')
        if type(bound) is not BoundBrowserSession or type(authority) is not AtomicSessionAuthority or bound.authority is not authority or bound.engine is not authority.engine:
            raise ValueError('invalid_browser_binding')
        if (bound._validate_request is not cb.validate_cb_operational_request or bound._validate_result is not cb.validate_cb_result or
            authority._validate_request is not cb.validate_cb_operational_request or authority._validate_result is not cb.validate_cb_result or authority._version != cb.CB_VERSION):
            raise ValueError('invalid_browser_contract')
        cb.validate_cb_operational_request(dict(operation='observe',actor=reference['identity'],session=reference,closed=False))
        if type(viewport) is not dict or set(viewport) != {'width','height'} or type(viewport['width']) is not int or type(viewport['height']) is not int or not 1 <= viewport['width'] <= 2048 or not 1 <= viewport['height'] <= 1536:
            raise ValueError('invalid_viewport')
        env_binding = None
        if environment is not None:
            try:
                env_binding = validate_environment_binding(
                    environment,
                    expected_session_id=session_id,
                    require_browser=True,
                    require_ready=True,
                )
            except EnvironmentTransportError as exc:
                raise _error(exc.status, exc.code) from None
        scope=(principal,profile,session_id)
        self._authorize(scope)
        current=await authority.query()
        self._authorize(scope)
        if current != dict(session=reference,closed=False,status='confirmed') or any(bound._identity[k] != reference[k] for k in bound._identity):
            raise ValueError('stale_browser_binding')
        if scope in self._bindings or any(v['authority'] is authority or v['bound'].engine is bound.engine for v in self._bindings.values()):
            raise ValueError('duplicate_browser_binding')
        engine = bound.engine
        tracker = getattr(getattr(engine, '_driver', engine), 'pointer_tracker', None)
        if not isinstance(tracker, PointerTelemetryTracker):
            tracker = PointerTelemetryTracker(
                scene_generation=reference['generation'], window_generation=reference['generation'],
            )
        self.streams.bind_pointer(session_id, tracker)
        self._bindings[scope]=dict(
            scope=scope,
            bound=bound,
            authority=authority,
            reference=deepcopy(reference),
            viewport=dict(viewport),
            close=close_callback,
            environment=env_binding,
            downloads=[],
            pointer=tracker,
            pointer_owner='agent' if reference['control_owner'] == reference['identity'] else 'human',
            lock=asyncio.Lock(),
            closing=False,
            uncertain=threading.Event(),
            uncertainty_guard=threading.Lock(),
            uncertainty_seq=0,
        )

    async def bind_environment(self, *, principal, profile, session_id, environment):
        """Attach or update an explicit Seam-4 environment descriptor on an existing binding."""
        if not self._owner_loop():
            raise RuntimeError('owner_loop_required')
        scope = (principal, profile, session_id)
        binding = self._bindings.get(scope)
        if binding is None:
            raise _error(503, 'BROWSER_UNAVAILABLE')
        try:
            env_binding = validate_environment_binding(
                environment,
                expected_session_id=session_id,
                require_browser=True,
                require_ready=True,
            )
        except EnvironmentTransportError as exc:
            raise _error(exc.status, exc.code) from None
        async with binding['lock']:
            self._authorize(scope)
            binding['environment'] = env_binding
            if hasattr(binding['bound'].engine, 'environment'):
                binding['bound'].engine.environment = env_binding
            if hasattr(binding['bound'].engine, 'downloads_dir'):
                binding['bound'].engine.downloads_dir = env_binding.handoff_dir
            return env_binding.to_dict()

    def _check_binding_environment(self, binding, expected_environment_id=None):
        env = binding.get('environment')
        if env is None:
            if expected_environment_id is not None:
                raise _error(409, 'ENVIRONMENT_MISMATCH')
            return None
        try:
            validated = validate_environment_binding(
                env,
                expected_environment_id=expected_environment_id,
                expected_session_id=binding['scope'][2],
                require_browser=True,
                require_ready=True,
            )
        except EnvironmentTransportError as exc:
            raise _error(exc.status, exc.code) from None
        # Never allow a VM environment binding to execute on a local host engine.
        engine = binding['bound'].engine
        engine_transport = getattr(engine, 'transport_mode', None)
        if validated.kind == 'vm' and engine_transport in ('egolite_persistent', 'egolite_ephemeral', 'wpe_native'):
            raise _error(503, 'VM_TRANSPORT_UNAVAILABLE')
        return validated

    def call(self, operation, payload, identity):
        if self._owner_loop():raise _error(503,'BROWSER_UNAVAILABLE')
        if not self.loop.is_running() or self.loop.is_closed():raise _error(503,'BROWSER_UNAVAILABLE')
        if type(payload) is not dict:raise _error(400,'BROWSER_BAD_REQUEST')
        if type(identity) is not dict:raise _error(401,'AUTH_REQUIRED')
        payload,identity=dict(payload),dict(identity)
        ticket={'timed_out':threading.Event(),'binding':None}
        future=asyncio.run_coroutine_threadsafe(self._call(operation,payload,identity,ticket),self.loop)
        try:return future.result(self.timeout)
        except FutureTimeout:
            ticket['timed_out'].set()
            binding=ticket['binding']
            if binding is None:self._uncertain.set()
            else:
                with binding['uncertainty_guard']:
                    binding['uncertainty_seq']+=1
                    binding['uncertain'].set()
            # Do not cancel the in-flight effect or release its fence.
            raise _error(503,'BROWSER_UNKNOWN') from None
        except BrowserHostError:raise
        except Exception:raise _error(503,'BROWSER_UNKNOWN') from None

    def _collect_pointer_snapshot(self, handle, *, generation=None, viewport=None):
        row = self._handles.get(handle)
        if row is None:
            return None
        binding = row['binding']
        scope = binding['scope']
        sid = scope[2] if isinstance(scope, tuple) and len(scope) >= 3 else None
        bound = binding.get('bound')
        engine = getattr(bound, 'engine', None) if bound is not None else None
        engine_snap = engine.pointer_state() if (engine is not None and callable(getattr(engine, 'pointer_state', None))) else None
        engine_scene = getattr(engine, 'scene_generation', None)
        engine_window = getattr(engine, 'window_generation', None)
        stream = self.streams.get_stream(sid) if (self.streams is not None and sid and callable(getattr(self.streams, 'get_stream', None))) else None
        paused = bool(self.handoffs.is_session_paused(sid)) if (self.handoffs is not None and sid and callable(getattr(self.handoffs, 'is_session_paused', None))) else False
        stream_env = None
        if isinstance(stream, dict) and callable(getattr(self.streams, 'pointer_state', None)) and sid and type(generation) is int and isinstance(viewport, dict):
            try:
                stream_env = self.streams.pointer_state(sid, handle=handle, generation=generation, viewport=viewport)
            except Exception:
                stream_env = None
        return {
            'session_id': sid,
            'paused': paused,
            'stream': deepcopy(stream) if isinstance(stream, dict) else None,
            'engine_snap': deepcopy(engine_snap) if isinstance(engine_snap, dict) else None,
            'stream_env': deepcopy(stream_env) if isinstance(stream_env, dict) else None,
            'scene_generation': engine_scene if type(engine_scene) is int else None,
            'window_generation': engine_window if type(engine_window) is int else None,
        }

    async def _owner_pointer_snapshot(self, handle, *, generation=None, viewport=None):
        return self._collect_pointer_snapshot(handle, generation=generation, viewport=viewport)

    def get_pointer_snapshot(self, handle, *, generation=None, viewport=None):
        """Thread-safe owner-loop snapshot of pointer, stream, and handoff state for a handle."""
        if type(handle) is not str or len(handle) != 32 or any(x not in '0123456789abcdef' for x in handle):
            raise _error(400, 'BROWSER_BAD_REQUEST')
        if self._owner_loop():
            return self._collect_pointer_snapshot(handle, generation=generation, viewport=viewport)
        if self._closed or not self.loop.is_running() or self.loop.is_closed():
            raise _error(503, 'BROWSER_UNAVAILABLE')
        future = asyncio.run_coroutine_threadsafe(
            self._owner_pointer_snapshot(handle, generation=generation, viewport=viewport),
            self.loop,
        )
        try:
            return future.result(self.timeout)
        except FutureTimeout:
            raise _error(503, 'BROWSER_UNKNOWN') from None
        except BrowserHostError:
            raise
        except Exception:
            raise _error(503, 'BROWSER_UNKNOWN') from None

    @staticmethod
    def _pointer_handle(handle):
        if type(handle) is not str or len(handle) != 32 or any(ch not in '0123456789abcdef' for ch in handle):
            raise _error(400, 'BROWSER_BAD_REQUEST')

    def _check_pointer_access(self, row, identity):
        scope = row['binding']['scope']
        if identity is not None and self._identity(identity) != scope[:2]:
            raise _error(403, 'BROWSER_DENIED')
        self._authorize(scope)

    def _pointer_row(self, handle, generation, viewport, identity):
        self._pointer_handle(handle)
        if generation is not None and (type(generation) is not int or generation < 1):
            raise _error(400, 'BROWSER_BAD_REQUEST')
        row = self._handles.get(handle)
        if row is None:
            raise _error(410, 'BROWSER_HANDLE_EXPIRED')
        self._check_pointer_access(row, identity)
        fence = row['pointer_fence']
        if self.clock() >= row['deadline']:
            raise _error(410, 'BROWSER_HANDLE_EXPIRED')
        if generation is not None and generation != fence['generation']:
            raise _error(409, 'BROWSER_STALE')
        if viewport is not None and viewport != row['binding']['viewport']:
            raise _error(409, 'BROWSER_STALE')
        return row, fence

    def _read_pointer_batch(self, row, fence, since_seq, identity):
        self._check_pointer_access(row, identity)
        if type(since_seq) is not int or not 0 <= since_seq <= 9007199254740991:
            raise _error(400, 'BROWSER_BAD_REQUEST')
        binding = row['binding']
        tracker = binding['pointer']
        cursor = max(since_seq, fence['floor'])
        events, dropped, snap = tracker.read(cursor, limit=256)
        context = self.streams.pointer_context(binding['scope'][2], tracker)
        owner, connected, mode = context or (binding['pointer_owner'], True, 'normal')

        terminal = fence['terminal']
        if terminal is not None:
            event, owner, connected = terminal
            if cursor > event['seq']:
                raise _error(400, 'BROWSER_BAD_REQUEST')
            # Once sealed, the old generation can drain only through its terminal.
            events = [e for e in events if e['seq'] < event['seq']]
            if len(events) < 256 and cursor < event['seq']:
                events.append(event)
            snap = tracker._snapshot(events[-1] if len(events) == 256 else event)
            if snap['event_seq'] < event['seq']:
                owner, connected = 'agent', True
        elif cursor > snap['event_seq']:
            raise _error(400, 'BROWSER_BAD_REQUEST')
        elif self._unknown(binding) and snap['pointer']['state'] not in ('paused', 'disconnected'):
            raise _error(503, 'BROWSER_UNKNOWN')
        else:
            # A disconnect or pause can be followed immediately by release/reconnect.
            # An existing cursor still observes the first boundary before it ends.
            for idx, event in enumerate(events):
                if event['state'] in ('paused', 'disconnected'):
                    events = events[:idx+1]
                    snap = tracker._snapshot(event)
                    connected = event['state'] != 'disconnected'
                    owner = ('human' if event['source_kind'] == 'lifecycle' else owner) if connected else 'none'
                    break
            if snap['pointer']['state'] == 'disconnected':
                owner, connected = 'none', False

        return build_browser_pointer_batch(
            handle=row['handle'], generation=fence['generation'], viewport=binding['viewport'],
            owner=owner if connected else 'none', connected=connected, mode=mode,
            snapshot=snap, events=events, dropped_move_count=dropped,
        )

    def _pointer_on_owner(self, fn, *args):
        if self._owner_loop():
            return fn(*args)
        if not self.loop.is_running() or self.loop.is_closed():
            raise _error(503, 'BROWSER_UNAVAILABLE')

        async def read():
            return fn(*args)

        future = asyncio.run_coroutine_threadsafe(read(), self.loop)
        try:
            return future.result(self.timeout)
        except FutureTimeout:
            future.cancel()
            raise _error(503, 'BROWSER_UNAVAILABLE') from None

    def get_pointer_events(self, handle, *, generation=None, viewport=None, since_seq=0, identity=None):
        """Drain a handle's generation-scoped events through the authorized owner loop."""
        def read():
            row, fence = self._pointer_row(handle, generation, viewport, identity)
            return self._read_pointer_batch(row, fence, since_seq, identity)

        return self._pointer_on_owner(read)

    def subscribe_pointer(self, handle, *, generation=None, viewport=None, since_seq=0, identity=None):
        """Return an initial batch, a blocking wake-up cursor, and a fenced reader."""
        def subscribe():
            row, fence = self._pointer_row(handle, generation, viewport, identity)
            tracker = row['binding']['pointer']
            subscription = tracker.subscribe()
            try:
                initial = self._read_pointer_batch(row, fence, since_seq, identity)
            except BaseException:
                subscription.close()
                raise

            def read(cursor):
                return self._pointer_on_owner(self._read_pointer_batch, row, fence, cursor, identity)

            def terminal(batch):
                boundary = fence['terminal']
                return boundary is not None and batch['event_seq'] >= boundary[0]['seq']

            return initial, subscription, read, terminal

        return self._pointer_on_owner(subscribe)

    def _seal_pointer_handle(self, row, event, owner, connected):
        fence = row['pointer_fence']
        if fence['terminal'] is None:
            fence['terminal'] = (event, owner, connected)

    def _disconnect_pointer_handle(self, row):
        tracker = row['binding']['pointer']
        snap = tracker.snapshot()
        # Handle disconnects are local to this preview and leave other handles valid.
        event = {
            **snap['pointer'], 'seq': snap['event_seq'] + 1,
            'scene_generation': snap['scene_generation'], 'window_generation': snap['window_generation'],
            'timestamp_ms': time.time_ns() // 1_000_000, 'monotonic_ms': time.monotonic_ns() / 1_000_000.0,
            'state': 'disconnected', 'button_down': False, 'drag_origin': None,
            'confirmed': True, 'action_id': 'disconnect_' + uuid.uuid4().hex, 'source_kind': 'lifecycle',
        }
        self._seal_pointer_handle(row, event, 'none', False)
        tracker.notify()

    def _publish_pointer_owner(self, binding, owner, generation=None):
        tracker = binding['pointer']
        previous = tracker.snapshot()['event_seq']
        if generation is None and binding['pointer_owner'] == owner:
            return
        binding['pointer_owner'] = owner
        action_id = 'control_' + uuid.uuid4().hex
        sid = binding['scope'][2]
        if self.streams.pointer_context(sid, tracker) is not None:
            self.streams.sync_generation(sid, input_owner=owner, action_id=action_id, force_owner_event=True)
        elif owner == 'human':
            tracker.mark_paused(action_id=action_id, confirmed=True)
        else:
            tracker.sync_generations(reset_idle=True, action_id=action_id, confirmed=True)
        event = tracker.read(previous, limit=1)[0][0]
        for row in self._handles.values():
            if row['binding'] is not binding:
                continue
            fence = row['pointer_fence']
            if generation is not None and generation != fence['generation']:
                self._seal_pointer_handle(row, event, owner, True)
                row['pointer_fence'] = dict(generation=generation, floor=event['seq']-1, terminal=None)
            elif generation is None:
                # Fresh subscriptions after handoff start at the new owner boundary.
                row['pointer_fence'] = dict(generation=fence['generation'], floor=event['seq']-1, terminal=None)

    @staticmethod
    def _accepts_action_id(fn):
        try:
            params = inspect.signature(fn).parameters.values()
        except (TypeError, ValueError):
            return False
        return any(p.name == 'action_id' or p.kind == inspect.Parameter.VAR_KEYWORD for p in params)

    async def _invoke_input(self, fn, *args):
        if self._accepts_action_id(fn):
            return await fn(*args, action_id='input_' + uuid.uuid4().hex)
        return await fn(*args)

    async def _inspect_wpe_cashier(self, binding):
        engine = binding['bound'].engine
        if getattr(engine, 'transport_mode', None) not in ('wpe_native', 'wpe_native_vm'):
            return None
        try:
            from deploy.mimi_cli.payment_handoff import classify_wpe_redirect
        except ImportError:
            return None
        try:
            url = await engine.current_url()
            parsed = urlsplit(url)
            # Query strings and fragments can carry credentials or arbitrary
            # provider names. Inspect only the address of the observed page.
            address = parsed._replace(query='', fragment='').geturl()
            decision = classify_wpe_redirect(address)
        except (EnvironmentTransportError, ValueError, TypeError):
            raise _error(503, 'WPE_URL_READBACK_UNCONFIRMED') from None
        channel = decision['channel'] if decision['handoff_kind'] == 'payment' else None
        hostname = parsed.hostname or ''
        # This PAY03 version has no native PayPal or Shop Pay launch channel.
        # Hand these official cashier origins to the human browser instead.
        if parsed.scheme == 'https' and not parsed.username and not parsed.password:
            if hostname in ('paypal.com', 'www.paypal.com', 'checkout.paypal.com'):
                channel = 'paypal'
            elif hostname in ('shop.app', 'pay.shopify.com') and (
                hostname == 'pay.shopify.com' or parsed.path.startswith(('/pay', '/checkout'))
            ):
                channel = 'shop_pay'
            elif hostname == 'payments.google.com':
                channel = 'google_pay'
        if parsed.scheme not in ('http', 'https'):
            # The coordinator accepts web origins only. Native scheme payloads
            # may carry checkout tokens, so publish the provider origin alone.
            address = {
                'weixin': 'https://pay.weixin.qq.com', 'wechat': 'https://pay.weixin.qq.com',
                'alipay': 'https://mclient.alipay.com', 'alipays': 'https://mclient.alipay.com',
            }.get(parsed.scheme)
        if not channel:
            return False
        if not address:
            return False
        sid = binding['scope'][2]
        active = self.handoffs.active_handoff(sid)
        if active and active['reason'] == 'payment' and active['provider_id'] == channel:
            return True
        env = binding.get('environment')
        record = self.handoffs.request_handoff(
            session_id=sid, reason='payment', target_url=address,
            provider_id=channel, environment_id=env.environment_id if env else None,
            details={'capability_id': 'PAY03', 'channel': channel},
        )
        binding.pop('agent_observation', None)
        self._publish_pointer_owner(binding, 'human')
        if callable(self.payment_handoff_event_sink):
            event = record['event']
            event['payload'].update(capability_id='PAY03', channel=channel)
            self.payment_handoff_event_sink(event)
        return True

    @staticmethod
    async def _probe_engine_state(engine, *, allow_screenshot=True):
        url = None
        frame_sha256 = None
        url_fn = getattr(engine, 'current_url', None)
        if callable(url_fn):
            try:
                res_url = await url_fn()
                if isinstance(res_url, str):
                    url = res_url[:2048]
            except Exception:
                url = None
        if allow_screenshot:
            shot_fn = getattr(engine, 'screenshot', None)
            if callable(shot_fn):
                try:
                    raw = await shot_fn()
                    if isinstance(raw, (bytes, bytearray)) and raw:
                        frame_sha256 = hashlib.sha256(bytes(raw)).hexdigest()
                except Exception:
                    frame_sha256 = None
        return url, frame_sha256

    def _identity(self, identity):
        if type(identity) is not dict or identity.get('authenticated') is not True or not _text(identity.get('principal')) or not _text(identity.get('profile')):
            raise _error(401,'AUTH_REQUIRED')
        return identity['principal'],identity['profile']

    def _authorize(self, scope):
        try:allowed=self.authorizer(principal=scope[0],profile=scope[1],session_id=scope[2])
        except Exception:allowed=False
        if allowed is not True:raise _error(403,'BROWSER_DENIED')

    def _unknown(self, binding):
        return self._uncertain.is_set() or binding['uncertain'].is_set()

    def _attach(self, ticket, binding):
        ticket['binding']=binding
        if ticket['timed_out'].is_set():
            with binding['uncertainty_guard']:
                binding['uncertainty_seq']+=1
                binding['uncertain'].set()
            raise _error(503,'BROWSER_UNKNOWN')

    @staticmethod
    def _validate_current(binding, current):
        try:
            bound,authority=binding['bound'],binding['authority']
            if (bound.authority is not authority or bound.engine is not authority.engine or
                    type(current) is not dict or set(current)!={'session','closed','status'} or
                    type(current['closed']) is not bool or current['status'] not in ('confirmed','unknown')):
                raise ValueError('binding_changed')
            ref=current['session']
            cb.validate_cb_operational_request(dict(operation='observe',actor=ref['identity'],session=ref,closed=current['closed']))
            if any(ref[k]!=binding['reference'][k] for k in BoundBrowserSession._identity_fields):
                raise ValueError('binding_changed')
        except Exception:
            binding['uncertain'].set()
            raise _error(503,'BROWSER_UNKNOWN') from None

    @staticmethod
    def _fields(payload, keys):
        if type(payload) is not dict or set(payload)!=set(keys):raise _error(400,'BROWSER_BAD_REQUEST')

    @staticmethod
    def _state(binding, row, current, uncertain):
        ref=current['session'];owner=ref['control_owner']
        return dict(version='browser-ui/1',handle=row['handle'],generation=ref['generation'],
            control='agent' if owner==ref['identity'] else ('self' if owner==row['actor'] else 'other'),
            status='closed' if current['closed'] else ('unknown' if uncertain or current['status']=='unknown' else 'confirmed'),viewport=dict(binding['viewport']))

    @staticmethod
    def _result(result):
        if result['outcome']=='success':return
        if result['outcome']=='unknown':raise _error(503,'BROWSER_UNKNOWN')
        if result['reason']=='stale':raise _error(409,'BROWSER_STALE')
        raise _error(403,'BROWSER_DENIED')

    def _sync_control_visibility(self, binding, ref):
        """Mirror C-B control ownership to HandoffCoordinator for bidirectional visibility."""
        sid = binding['scope'][2]
        env = binding.get('environment')
        env_id = env.environment_id if isinstance(env, BrowserEnvironmentBinding) else None
        owner = 'agent' if ref['control_owner'] == ref['identity'] else 'human'
        self._publish_pointer_owner(binding, owner, ref['generation'])
        self.webrtc.notify_control_changed(binding, ref)
        try:
            self.handoffs.record_takeover_control(
                sid,
                control_owner=owner,
                generation=ref['generation'],
                environment_id=env_id,
                initiated_by='user' if owner == 'human' else 'agent',
            )
        except Exception:
            pass

    def _timer(self, row):
        if row.get('timer') is not None:row['timer'].cancel()
        row['timer']=self.loop.call_later(max(0,row['deadline']-self.clock()),self._start_expiry,row['handle'])

    def _start_expiry(self, handle):
        if handle in self._handles:asyncio.create_task(self._expire(handle))

    async def _expire(self, handle):
        row=self._handles.get(handle)
        if row is None:return
        binding=row['binding']
        async with binding['lock']:
            if self._handles.get(handle) is not row:return
            if self.clock() < row['deadline']:
                self._timer(row);return
            await self.webrtc.close_handle(handle)
            self._disconnect_pointer_handle(row)
            self._handles.pop(handle,None)
            if self._unknown(binding):return
            current=await binding['authority'].query()
            try:self._validate_current(binding,current)
            except BrowserHostError:return
            ref=current['session']
            if current['status']=='unknown':return
            if row['owned_generation']==ref['generation'] and ref['control_owner']==row['actor']:
                try:self._authorize(binding['scope'])
                except BrowserHostError:
                    binding['uncertain'].set()
                    return
                try:
                    res = await binding['bound'].release(row['actor'],ref)
                    self._result(res)
                    self._sync_control_visibility(binding, res['session'])
                except BaseException:binding['uncertain'].set()

    async def _call(self, operation, payload, identity, ticket):
        if self._closed:raise _error(503,'BROWSER_UNAVAILABLE')
        principal,profile=self._identity(identity)
        if operation in ('context','open'):
            self._fields(payload,('session_id',))
            if not _text(payload['session_id']):raise _error(400,'BROWSER_BAD_REQUEST')
            scope=(principal,profile,payload['session_id']);self._authorize(scope)
            binding=self._bindings.get(scope)
            if binding is not None:self._attach(ticket,binding)
            if operation=='context':
                if binding is None:return dict(version='browser-ui/1',session_id=scope[2],availability='unconfigured')
                async with binding['lock']:
                    self._authorize(scope)
                    current=await binding['authority'].query()
                    self._validate_current(binding,current)
                    self._authorize(scope)
                    availability='paused' if self._unknown(binding) or current['status']=='unknown' or current['closed'] or self.handoffs.is_session_paused(scope[2]) else 'available'
                    return dict(version='browser-ui/1',session_id=scope[2],availability=availability)
            if binding is None:raise _error(503,'BROWSER_UNAVAILABLE')
            async with binding['lock']:
                self._authorize(scope)
                if self._unknown(binding):raise _error(503,'BROWSER_UNKNOWN')
                current=await binding['authority'].query()
                self._validate_current(binding,current)
                self._authorize(scope)
                if self._unknown(binding):raise _error(503,'BROWSER_UNKNOWN')
                if current['status']=='unknown':raise _error(503,'BROWSER_UNKNOWN')
                if current['closed']:raise _error(503,'BROWSER_UNAVAILABLE')
                if len(self._handles)>=128:raise _error(503,'BROWSER_UNAVAILABLE')
                handle=uuid.uuid4().hex;now=self.clock()
                row=dict(handle=handle,actor='opaque:'+uuid.uuid4().hex,binding=binding,deadline=now+30,last_renew=now-10,owned_generation=None,timer=None)
                row['pointer_fence'] = dict(generation=current['session']['generation'],
                    floor=binding['pointer'].snapshot()['event_seq'], terminal=None)
                self._handles[handle]=row;self._timer(row)
                return self._state(binding,row,current,False)
        if operation in ('handoff_request','handoff_resume','handoff_cancel','handoff_status'):
            return await self._call_handoff(operation,payload,principal,profile,ticket)
        if operation in ('stream_status', 'stream_mode'):
            return await self._call_stream(operation, payload, principal, profile, ticket)
        if operation in ('webrtc_status', 'webrtc_offer', 'webrtc_ice', 'webrtc_mode', 'webrtc_close'):
            return await self._call_webrtc(operation, payload, principal, profile, identity, ticket)
        if operation == 'downloads':
            return await self._call_downloads(payload,principal,profile,ticket)
        if operation not in ('status','frame','takeover','release','renew','input','navigate','disconnect'):
            raise _error(400,'BROWSER_BAD_REQUEST')
        if operation=='status':self._fields(payload,('handle',))
        elif operation=='navigate':
            self._fields(payload,('handle','generation','url'))
            nav_url=payload.get('url')
            if type(nav_url) is not str or not nav_url or nav_url!=nav_url.strip() or len(nav_url)>2048 or '\0' in nav_url:
                raise _error(400,'BROWSER_BAD_REQUEST')
            parsed_nav=urlsplit(nav_url)
            if parsed_nav.scheme not in ('http','https') or not parsed_nav.netloc:
                raise _error(400,'BROWSER_BAD_REQUEST')
        elif operation=='input':
            kind = payload.get('kind') if type(payload) is dict else None
            input_fields = {
                'click': ('handle', 'generation', 'kind', 'x', 'y'),
                'move': ('handle', 'generation', 'kind', 'x', 'y'),
                'mouse_down': ('handle', 'generation', 'kind', 'x', 'y'),
                'mouse_up': ('handle', 'generation', 'kind', 'x', 'y'),
                'drag': ('handle', 'generation', 'kind', 'x1', 'y1', 'x2', 'y2'),
                'key': ('handle', 'generation', 'kind', 'key'),
                'type_text': ('handle', 'generation', 'kind', 'text'),
                'scroll': ('handle', 'generation', 'kind', 'dx', 'dy'),
            }
            if kind not in input_fields:
                raise _error(400, 'BROWSER_BAD_REQUEST')
            if kind in ('mouse_down', 'mouse_up') and 'button' in payload:
                self._fields(payload, (*input_fields[kind], 'button'))
            else:
                self._fields(payload, input_fields[kind])
        else:self._fields(payload,('handle','generation'))
        handle=payload.get('handle')
        if type(handle) is not str or len(handle)!=32 or any(x not in '0123456789abcdef' for x in handle):raise _error(400,'BROWSER_BAD_REQUEST')
        if operation!='status' and (type(payload['generation']) is not int or payload['generation']<1):raise _error(400,'BROWSER_BAD_REQUEST')
        row=self._handles.get(handle)
        if row is None:raise _error(410,'BROWSER_HANDLE_EXPIRED')
        binding=row['binding'];scope=binding['scope']
        if (principal,profile)!=scope[:2]:raise _error(403,'BROWSER_DENIED')
        self._attach(ticket,binding)
        async with binding['lock']:
            if self._handles.get(handle) is not row:raise _error(410,'BROWSER_HANDLE_EXPIRED')
            if self.clock()>=row['deadline']:
                # Drop only on the owner loop; cleanup remains serialized.
                self.loop.call_soon(self._start_expiry,handle)
                raise _error(410,'BROWSER_HANDLE_EXPIRED')
            self._authorize(scope)
            current=await binding['authority'].query()
            self._validate_current(binding,current)
            self._authorize(scope)
            if self.clock()>=row['deadline']:
                self.loop.call_soon(self._start_expiry,handle)
                raise _error(410,'BROWSER_HANDLE_EXPIRED')
            if operation=='status':return self._state(binding,row,current,self._unknown(binding))
            if self._unknown(binding) or current['status']=='unknown':raise _error(503,'BROWSER_UNKNOWN')
            ref=current['session']
            if ref['generation']!=payload['generation']:raise _error(409,'BROWSER_STALE')
            if current['closed']:raise _error(410,'BROWSER_HANDLE_EXPIRED')
            if operation=='renew':
                now=self.clock()
                if now-row['last_renew']<10:raise _error(400,'BROWSER_BAD_REQUEST')
                row['last_renew']=now;row['deadline']=now+30;self._timer(row)
                return self._state(binding,row,current,False)
            if operation=='disconnect':
                released=False
                await self.webrtc.close_handle(handle)
                if row['owned_generation']==ref['generation'] and ref['control_owner']==row['actor']:
                    result=await binding['bound'].release(row['actor'],ref);self._result(result);released=True
                    self._disconnect_pointer_handle(row)
                    self._sync_control_visibility(binding,result['session'])
                else:
                    self._disconnect_pointer_handle(row)
                self._handles.pop(handle,None);row['timer'].cancel()
                return dict(released=released)
            if operation=='takeover':
                result=await binding['bound'].takeover(row['actor'],ref);self._result(result);row['owned_generation']=result['session']['generation']
                self._sync_control_visibility(binding,result['session'])
            elif operation=='release':
                result=await binding['bound'].release(row['actor'],ref);self._result(result);row['owned_generation']=None
                self._sync_control_visibility(binding,result['session'])
            else:
                exec_actor=row['actor']
                if operation=='navigate':
                    if self.handoffs.is_session_paused(scope[2]) and ref['control_owner']!=row['actor']:
                        raise _error(409,'HANDOFF_REQUIRED')
                    if ref['control_owner']==ref['identity']:
                        exec_actor=ref['identity']
                    nav_fn=binding['bound'].engine.navigate
                    effect=lambda: self._invoke_input(nav_fn, payload['url'])
                elif operation=='input' and payload['kind']=='click':
                    x,y=payload['x'],payload['y'];v=binding['viewport']
                    if any(type(n) not in (int,float) for n in (x,y)) or not (0<=x<v['width'] and 0<=y<v['height']):raise _error(400,'BROWSER_BAD_REQUEST')
                    click_fn = binding['bound'].engine.click
                    effect=lambda: self._invoke_input(click_fn, x, y)
                elif operation=='input' and payload['kind']=='move':
                    x,y=payload['x'],payload['y'];v=binding['viewport']
                    if any(type(n) not in (int,float) for n in (x,y)) or not (0<=x<v['width'] and 0<=y<v['height']):raise _error(400,'BROWSER_BAD_REQUEST')
                    move_fn = getattr(binding['bound'].engine, 'move', None)
                    if not callable(move_fn):raise _error(400,'WPE_OPERATION_UNSUPPORTED')
                    effect=lambda: self._invoke_input(move_fn, x, y)
                elif operation=='input' and payload['kind'] in ('mouse_down', 'mouse_up'):
                    x,y=payload['x'],payload['y'];v=binding['viewport']
                    button=payload.get('button', 'left')
                    if any(type(n) not in (int,float) for n in (x,y)) or not (0<=x<v['width'] and 0<=y<v['height']) or button not in ('left','middle','right'):raise _error(400,'BROWSER_BAD_REQUEST')
                    mouse_fn = getattr(binding['bound'].engine, payload['kind'], None)
                    if not callable(mouse_fn):raise _error(400,'WPE_OPERATION_UNSUPPORTED')
                    effect=(lambda fn=mouse_fn, bx=x, by=y, btn=button: fn(bx, by, button=btn, action_id='input_' + uuid.uuid4().hex) if self._accepts_action_id(fn) else fn(bx, by, button=btn))
                elif operation=='input' and payload['kind']=='drag':
                    x1,y1,x2,y2=payload['x1'],payload['y1'],payload['x2'],payload['y2'];v=binding['viewport']
                    if any(type(n) not in (int,float) for n in (x1,y1,x2,y2)) or not (0<=x1<v['width'] and 0<=y1<v['height'] and 0<=x2<v['width'] and 0<=y2<v['height']):raise _error(400,'BROWSER_BAD_REQUEST')
                    drag_fn = getattr(binding['bound'].engine, 'drag', None)
                    if not callable(drag_fn):raise _error(400,'WPE_OPERATION_UNSUPPORTED')
                    effect=lambda: self._invoke_input(drag_fn, x1, y1, x2, y2)
                elif operation=='input' and payload['kind']=='key':
                    key=payload['key']
                    if type(key) is not str or not key or len(key)>128 or '\x00' in key:raise _error(400,'BROWSER_BAD_REQUEST')
                    effect=lambda: self._invoke_input(binding['bound'].engine.key, key)
                elif operation=='input' and payload['kind']=='type_text':
                    text_val=payload['text']
                    if type(text_val) is not str or not text_val or len(text_val)>4096 or '\x00' in text_val:raise _error(400,'BROWSER_BAD_REQUEST')
                    type_fn=getattr(binding['bound'].engine,'type_text',None)
                    if not callable(type_fn):raise _error(400,'WPE_OPERATION_UNSUPPORTED')
                    effect=lambda: self._invoke_input(type_fn, text_val)
                elif operation=='input' and payload['kind']=='scroll':
                    dx,dy=payload['dx'],payload['dy']
                    if type(dx) is not int or type(dy) is not int or abs(dx)>100000 or abs(dy)>100000:raise _error(400,'BROWSER_BAD_REQUEST')
                    scroll_fn=getattr(binding['bound'].engine,'scroll',None)
                    if not callable(scroll_fn):raise _error(400,'WPE_OPERATION_UNSUPPORTED')
                    effect=lambda: self._invoke_input(scroll_fn, dx, dy)
                else:
                    if self.handoffs.is_screenshot_blocked(scope[2]) or await self._inspect_wpe_cashier(binding):
                        raise _error(409,'HANDOFF_REQUIRED')
                    effect=binding['bound'].engine.screenshot
                denied=[False];expired=[False]
                async def guarded():
                    if self._unknown(binding):raise _error(503,'BROWSER_UNKNOWN')
                    if self.clock()>=row['deadline']:
                        expired[0]=True
                        raise _error(410,'BROWSER_HANDLE_EXPIRED')
                    try:self._authorize(scope)
                    except BrowserHostError:
                        denied[0]=True
                        raise
                    return await effect()
                try:
                    result,value=await binding['bound']._execute('observe' if operation=='frame' else 'input',exec_actor,ref,guarded)
                except EnvironmentTransportError as exc:
                    raise _error(exc.status, exc.code) from None
                if expired[0]:
                    self.loop.call_soon(self._start_expiry,handle)
                    raise _error(410,'BROWSER_HANDLE_EXPIRED')
                if denied[0]:raise _error(403,'BROWSER_DENIED')
                self._result(result)
                if operation in ('navigate', 'input'):
                    self.webrtc.notify_scene_dirty(binding)
                    await self._inspect_wpe_cashier(binding)
                if operation=='frame':
                    if self.handoffs.is_screenshot_blocked(scope[2]) or await self._inspect_wpe_cashier(binding):
                        raise _error(409,'HANDOFF_REQUIRED')
                    v=binding['viewport']
                    if (type(value) is not bytes or not 33<=len(value)<=4*1024*1024 or value[:8]!=b'\x89PNG\r\n\x1a\n' or value[8:16]!=b'\x00\x00\x00\rIHDR' or struct.unpack('>II',value[16:24])!=(v['width'],v['height']) or struct.unpack('>I',value[29:33])[0]!=(zlib.crc32(value[12:29]) & 0xffffffff)):
                        raise _error(503,'BROWSER_UNAVAILABLE')
                    current=await binding['authority'].query()
                    self._validate_current(binding,current);self._authorize(scope)
                    if self._unknown(binding):raise _error(503,'BROWSER_UNKNOWN')
                    if current['status']=='unknown':raise _error(503,'BROWSER_UNKNOWN')
                    if current['session']!=result['session'] or current['closed']!=result['closed']:
                        raise _error(409,'BROWSER_STALE')
                    state=self._state(binding,row,current,False)
                    encoded=base64.b64encode(value).decode('ascii')
                    if self.clock()>=row['deadline']:
                        self.loop.call_soon(self._start_expiry,handle)
                        raise _error(410,'BROWSER_HANDLE_EXPIRED')
                    return dict(state=state,frame=dict(mime='image/png',data_base64=encoded,width=v['width'],height=v['height']))
            current=await binding['authority'].query()
            self._validate_current(binding,current);self._authorize(scope)
            if self._unknown(binding):raise _error(503,'BROWSER_UNKNOWN')
            return self._state(binding,row,current,False)

    async def _is_binding_ready(self, scope):
        binding = self._bindings.get(scope)
        if binding is None or self._closed or self._unknown(binding):
            return False
        async with binding['lock']:
            if self._closed or self._unknown(binding) or binding['closing']:
                return False
            current = await binding['authority'].query()
            try:
                self._validate_current(binding, current)
            except BrowserHostError:
                return False
            return (
                not self._unknown(binding)
                and current['status'] == 'confirmed'
                and current['closed'] is False
            )

    async def _call_downloads(self, payload, principal, profile, ticket):
        allowed_keys = {'session_id', 'environment_id'}
        if 'session_id' not in payload or not set(payload).issubset(allowed_keys):
            raise _error(400, 'BROWSER_BAD_REQUEST')
        sid = payload.get('session_id')
        if not _text(sid):
            raise _error(400, 'BROWSER_BAD_REQUEST')
        env_id = payload.get('environment_id')
        if env_id is not None and not _text(env_id):
            raise _error(400, 'BROWSER_BAD_REQUEST')
        scope = (principal, profile, sid)
        self._authorize(scope)
        binding = self._bindings.get(scope)
        if binding is None:
            raise _error(503, 'BROWSER_UNAVAILABLE')
        self._attach(ticket, binding)
        async with binding['lock']:
            self._authorize(scope)
            env = self._check_binding_environment(binding, expected_environment_id=env_id)
            engine = binding['bound'].engine
            items = list(binding['downloads'])
            if hasattr(engine, 'list_downloads') and callable(engine.list_downloads):
                seen = {(d.get('path'), d.get('sha256')) for d in items}
                for rec in engine.list_downloads():
                    key = (rec.get('path'), rec.get('sha256'))
                    if key not in seen:
                        items.append(rec)
                        seen.add(key)
            return {
                'session_id': sid,
                'environment_id': env.environment_id if env else None,
                'handoff_dir': env.handoff_dir if env else getattr(engine, 'downloads_dir', None),
                'downloads': deepcopy(items),
            }

    async def _call_stream(self, operation, payload, principal, profile, ticket):
        allowed_keys = {'session_id', 'mode'} if operation == 'stream_mode' else {'session_id'}
        if 'session_id' not in payload or not set(payload).issubset(allowed_keys):
            raise _error(400, 'BROWSER_BAD_REQUEST')
        sid = payload.get('session_id')
        if not _text(sid):
            raise _error(400, 'BROWSER_BAD_REQUEST')
        scope = (principal, profile, sid)
        self._authorize(scope)
        binding = self._bindings.get(scope)
        if binding is None:
            raise _error(503, 'BROWSER_UNAVAILABLE')
        self._attach(ticket, binding)
        async with binding['lock']:
            self._authorize(scope)
            current = await binding['authority'].query()
            self._validate_current(binding, current)
            ref = current['session']
            env = binding.get('environment')
            env_id = env.environment_id if isinstance(env, BrowserEnvironmentBinding) else 'env:host:local'
            engine = binding['bound'].engine
            profile_dir = getattr(engine, 'profile_dir', None) or getattr(engine, 'user_data_dir', None) or ''
            input_owner = 'agent' if ref['control_owner'] == ref['identity'] else 'human'
            scene_gen = getattr(engine, 'scene_generation', ref['generation'])
            win_gen = getattr(engine, 'window_generation', ref['generation'])
            if self.streams.get_stream(sid) is None:
                self.streams.open_stream(
                    session_id=sid,
                    environment_id=env_id,
                    profile_dir=str(profile_dir),
                    mode='normal',
                    input_owner=input_owner,
                    scene_generation=scene_gen,
                    window_generation=win_gen,
                )
            else:
                self.streams.sync_generation(
                    sid,
                    scene_generation=scene_gen,
                    window_generation=win_gen,
                    input_owner=input_owner,
                )
            if operation == 'stream_status':
                return self.streams.get_stream(sid)
            mode = payload.get('mode')
            try:
                out = self.streams.switch_mode(sid, str(mode or ''))
            except SelkiesTransportError:
                raise _error(400, 'BROWSER_BAD_REQUEST') from None
            self.webrtc.notify_mode_changed(binding)
            return out

    async def _call_webrtc(self, operation, payload, principal, profile, identity, ticket):
        if operation == 'webrtc_status':
            self._fields(payload, ('handle', 'generation'))
        elif operation == 'webrtc_offer':
            allowed = {'handle', 'generation', 'type', 'sdp', 'mode'}
            required = {'handle', 'generation', 'type', 'sdp'}
            if not required.issubset(payload) or not set(payload).issubset(allowed):
                raise _error(400, 'BROWSER_BAD_REQUEST')
        elif operation == 'webrtc_ice':
            self._fields(payload, ('handle', 'peer_id', 'candidate'))
        elif operation == 'webrtc_mode':
            self._fields(payload, ('handle', 'generation', 'mode'))
        else:
            self._fields(payload, ('handle', 'peer_id'))

        handle = payload.get('handle')
        if type(handle) is not str or len(handle) != 32 or any(x not in '0123456789abcdef' for x in handle):
            raise _error(400, 'BROWSER_BAD_REQUEST')
        if 'generation' in payload and (type(payload['generation']) is not int or payload['generation'] < 1):
            raise _error(400, 'BROWSER_BAD_REQUEST')
        if 'peer_id' in payload and not _text(payload['peer_id']):
            raise _error(400, 'BROWSER_BAD_REQUEST')

        row = self._handles.get(handle)
        if row is None:
            if operation == 'webrtc_close':
                return await self.webrtc.close_peer(handle, payload['peer_id'])
            raise _error(410, 'BROWSER_HANDLE_EXPIRED')
        binding = row['binding']
        scope = binding['scope']
        if (principal, profile) != scope[:2]:
            raise _error(403, 'BROWSER_DENIED')
        self._attach(ticket, binding)
        async with binding['lock']:
            if self._handles.get(handle) is not row:
                if operation == 'webrtc_close':
                    return await self.webrtc.close_peer(handle, payload['peer_id'])
                raise _error(410, 'BROWSER_HANDLE_EXPIRED')
            if operation == 'webrtc_close':
                return await self.webrtc.close_peer(handle, payload['peer_id'])
            if self.clock() >= row['deadline']:
                self.loop.call_soon(self._start_expiry, handle)
                raise _error(410, 'BROWSER_HANDLE_EXPIRED')
            self._authorize(scope)
            if self._unknown(binding):
                raise _error(503, 'BROWSER_UNKNOWN')
            current = await binding['authority'].query()
            self._validate_current(binding, current)
            self._authorize(scope)
            if current['status'] == 'unknown':
                raise _error(503, 'BROWSER_UNKNOWN')
            if current['closed']:
                raise _error(410, 'BROWSER_HANDLE_EXPIRED')
            ref = current['session']
            if 'generation' in payload and ref['generation'] != payload['generation']:
                raise _error(409, 'BROWSER_STALE')
            if operation == 'webrtc_status':
                return await self.webrtc.status(row, current)
            if operation == 'webrtc_ice':
                return await self.webrtc.add_ice_candidate(handle, payload['peer_id'], payload['candidate'])
            if operation == 'webrtc_mode':
                mode = payload.get('mode')
                self.webrtc._ensure_stream_session(binding, current)
                try:
                    out = self.streams.switch_mode(scope[2], str(mode or ''))
                except SelkiesTransportError:
                    raise _error(400, 'BROWSER_BAD_REQUEST') from None
                self.webrtc.notify_mode_changed(binding)
                peer = self.webrtc.active_peer_for_handle(handle)
                if peer is not None:
                    out['codec'] = peer['codec']
                    out['peer_id'] = peer['peer_id']
                return out
            # webrtc_offer
            return await self.webrtc.create_answer(
                row,
                current,
                identity,
                sdp=payload['sdp'],
                offer_type=payload['type'],
                mode=payload.get('mode'),
            )

    async def _call_handoff(self, operation, payload, principal, profile, ticket):
        sid = payload.get('session_id')
        if not _text(sid):
            raise _error(400, 'BROWSER_BAD_REQUEST')
        scope = (principal, profile, sid)
        self._authorize(scope)
        binding = self._bindings.get(scope)
        if binding is not None:
            self._attach(ticket, binding)
        if operation == 'handoff_status':
            self._fields(payload, ('session_id',))
            status = self.handoffs.session_status(sid)
            if binding is not None:
                async with binding['lock']:
                    env = binding.get('environment')
                    if env is not None and not status.get('environment_id'):
                        status['environment_id'] = env.environment_id
                    if not self._unknown(binding):
                        current = await binding['authority'].query()
                        try:
                            self._validate_current(binding, current)
                        except BrowserHostError:
                            status['session_ready'] = False
                        else:
                            ref = current['session']
                            cb_human = ref['control_owner'] != ref['identity']
                            status['generation'] = ref['generation']
                            status['session_ready'] = (
                                current['status'] == 'confirmed' and current['closed'] is False
                            )
                            if cb_human:
                                status['control_owner'] = 'human'
                                status['human_takeover_active'] = True
            return status
        if operation == 'handoff_request':
            allowed_keys = {
                'session_id', 'reason', 'target_url', 'provider_id',
                'environment_id', 'initiated_by',
                'message_id', 'run_id', 'state_revision', 'details',
            }
            required_keys = {'session_id', 'reason', 'target_url'}
            if not required_keys.issubset(payload) or not set(payload).issubset(allowed_keys):
                raise _error(400, 'BROWSER_BAD_REQUEST')
            env_id = payload.get('environment_id')
            if binding is not None and env_id is None and binding.get('environment') is not None:
                env_id = binding['environment'].environment_id
            try:
                record = self.handoffs.request_handoff(
                    session_id=sid,
                    reason=payload['reason'],
                    target_url=payload['target_url'],
                    provider_id=payload.get('provider_id'),
                    environment_id=env_id,
                    initiated_by=payload.get('initiated_by'),
                    message_id=payload.get('message_id', 'msg-0'),
                    run_id=payload.get('run_id', 'run-0'),
                    state_revision=payload.get('state_revision', '0'),
                    details=payload.get('details'),
                )
                if binding is not None:
                    self._publish_pointer_owner(binding, 'human')
                return record
            except ValueError:
                raise _error(400, 'BROWSER_BAD_REQUEST') from None
        if operation == 'handoff_cancel':
            allowed_keys = {'session_id', 'handoff_id', 'message_id', 'run_id', 'state_revision'}
            if not {'session_id', 'handoff_id'}.issubset(payload) or not set(payload).issubset(allowed_keys):
                raise _error(400, 'BROWSER_BAD_REQUEST')
            try:
                record = self.handoffs.cancel_handoff(
                    payload['handoff_id'],
                    message_id=payload.get('message_id', 'msg-0'),
                    run_id=payload.get('run_id', 'run-0'),
                    state_revision=payload.get('state_revision', '0'),
                )
                if binding is not None:
                    self._publish_pointer_owner(binding, 'human' if self.handoffs.is_session_paused(sid) else 'agent')
                return record
            except ValueError:
                raise _error(404, 'HANDOFF_NOT_FOUND') from None
            except RuntimeError:
                raise _error(409, 'HANDOFF_STATE_CONFLICT') from None
        # handoff_resume
        allowed_keys = {'session_id', 'handoff_id', 'user_confirmed',
                        'message_id', 'run_id', 'state_revision'}
        if not {'session_id', 'handoff_id', 'user_confirmed'}.issubset(payload) or not set(payload).issubset(allowed_keys):
            raise _error(400, 'BROWSER_BAD_REQUEST')
        ready = await self._is_binding_ready(scope)
        try:
            record = self.handoffs.resume_after_user_auth(
                payload['handoff_id'],
                user_confirmed=payload['user_confirmed'] is True,
                session_ready=lambda _sid, _rec: ready,
                message_id=payload.get('message_id', 'msg-0'),
                run_id=payload.get('run_id', 'run-0'),
                state_revision=payload.get('state_revision', '0'),
            )
            if binding is not None:
                self._publish_pointer_owner(binding, 'human' if self.handoffs.is_session_paused(sid) else 'agent')
            return record
        except PermissionError:
            raise _error(403, 'AUTH_REQUIRED') from None
        except ValueError:
            raise _error(404, 'HANDOFF_NOT_FOUND') from None
        except RuntimeError as exc:
            code = 'HANDOFF_CANCELLED' if str(exc) == 'handoff_cancelled' else 'BROWSER_UNAVAILABLE'
            raise _error(409 if code == 'HANDOFF_CANCELLED' else 503, code) from None

    def _agent_scene(self, binding):
        engine = binding['bound'].engine
        return (getattr(engine, 'scene_generation', None),
                getattr(engine, 'window_generation', None))

    def _agent_observation(self, binding, snapshot):
        """Export only bounded semantic fields, never raw frames/engine metadata."""
        env = binding.get('environment')
        if (type(snapshot) is not PerceptionSnapshot or
                (not snapshot.atspi_available and snapshot.observation_source != 'webdriver-dom') or
                snapshot.session_id != binding['scope'][2] or
                snapshot.environment_id != (env.environment_id if env else None) or
                (snapshot.scene_generation, snapshot.window_generation) != self._agent_scene(binding)):
            raise _error(503, 'BROWSER_UNAVAILABLE')
        elements = []
        for element in snapshot.elements[:128]:
            clean = redact_sensitive_element(element.to_dict())
            if clean.get('sensitive'):
                clean['label'] = clean['value'] = '[REDACTED]'
            bounds = clean['bounds']
            if (len(bounds) != 4 or any(type(n) is not int or abs(n) > 100000 for n in bounds)):
                raise _error(503, 'BROWSER_UNAVAILABLE')
            elements.append({
                'role': str(clean['role'])[:160], 'label': str(clean['label'])[:256],
                'value': str(clean['value'])[:512] if clean['value'] is not None else None,
                'bounds': bounds, 'enabled': bool(clean['enabled']),
                'visible': bool(clean['visible']), 'sensitive': bool(clean['sensitive']),
            })
        value = redact_sensitive_data(dict(
            url=snapshot.url[:2048], title=snapshot.title[:256], elements=elements,
            truncated=len(snapshot.elements) > len(elements),
            observation_source=snapshot.observation_source or 'at-spi',
            scene_generation=snapshot.scene_generation, window_generation=snapshot.window_generation,
        ))
        if len(json.dumps(value).encode('utf-8')) > 65536:
            raise _error(503, 'BROWSER_UNAVAILABLE')
        return value

    async def agent_call(self, *, principal, profile, session_id, reference, operation, payload, environment_id=None, action_id=None, idempotency_key=None):
        if not self._owner_loop():raise RuntimeError('owner_loop_required')
        scope=(principal,profile,session_id);binding=self._bindings.get(scope)
        if binding is None:raise _error(503,'BROWSER_UNAVAILABLE')
        async with binding['lock']:
            self._authorize(scope)
            self._check_binding_environment(binding, expected_environment_id=environment_id)
            if self.handoffs.is_session_paused(session_id):raise _error(409,'HANDOFF_REQUIRED')
            if self._unknown(binding):raise _error(503,'BROWSER_UNKNOWN')
            current=await binding['authority'].query()
            self._validate_current(binding,current)
            if self._unknown(binding) or current['status']=='unknown':raise _error(503,'BROWSER_UNKNOWN')
            self._authorize(scope)
            if self.handoffs.is_session_paused(session_id):raise _error(409,'HANDOFF_REQUIRED')
            if current['session']!=reference:raise _error(409,'BROWSER_STALE')
            if current['closed'] or reference['control_owner'] != reference['identity']:
                raise _error(403, 'BROWSER_DENIED')
            if getattr(binding['bound'].engine, 'commit_status', None) == 'UNKNOWN':
                raise _error(503, 'BROWSER_UNKNOWN')
            if await self._inspect_wpe_cashier(binding):
                raise _error(409, 'HANDOFF_REQUIRED')
            if action_id is not None and not _text(action_id):
                raise _error(400, 'BROWSER_BAD_REQUEST')
            if idempotency_key is not None and not _text(idempotency_key):
                raise _error(400, 'BROWSER_BAD_REQUEST')
            if operation in ('click', 'key'):
                if type(payload) is not dict:
                    raise _error(400, 'BROWSER_BAD_REQUEST')
                observation = binding.get('agent_observation')
                if (not observation or payload.get('observation_id') != observation['id'] or
                        observation['reference'] != reference or
                        observation['scene'] != self._agent_scene(binding) or
                        observation['environment'] != binding.get('environment') or
                        self.clock() >= observation['deadline']):
                    raise _error(409, 'BROWSER_STALE')
                payload = {k: v for k, v in payload.items() if k != 'observation_id'}
            resolved_action_id = action_id
            resolved_idem_key = idempotency_key
            if operation in ('click', 'navigate', 'key') and (resolved_action_id is None or resolved_idem_key is None):
                seq = binding.get('action_seq', 0) + 1
                binding['action_seq'] = seq
                seed = json.dumps({'sid': session_id, 'op': operation, 'payload': payload, 'seq': seq}, sort_keys=True, separators=(',', ':'))
                digest = hashlib.sha256(seed.encode('utf-8')).hexdigest()[:16]
                if resolved_action_id is None:
                    resolved_action_id = (
                        f'act-{hashlib.sha256(f"{session_id}:{operation}:{resolved_idem_key}".encode()).hexdigest()[:16]}'
                        if resolved_idem_key is not None else f'act-{seq}-{digest}'
                    )
                if resolved_idem_key is None:
                    resolved_idem_key = f'idem-{resolved_action_id}' if action_id is not None else f'idem-{seq}-{digest}'
            if operation == 'observe' and type(payload) is dict and not payload:
                observe = getattr(binding['bound'].engine, 'observe_perception', None)
                if not callable(observe):
                    raise _error(503, 'BROWSER_UNAVAILABLE')
                async def effect():
                    return await observe(include_frame=False)
            elif operation == 'screenshot' and type(payload) is dict and not payload:
                effect = binding['bound'].engine.screenshot
            elif operation=='navigate' and type(payload) is dict and set(payload)=={'url'} and _text(payload['url']):
                if urlsplit(payload['url']).scheme not in ('http', 'https', 'file') and payload['url'] != 'about:blank':
                    raise _error(400, 'BROWSER_BAD_REQUEST')
                nav_fn = binding['bound'].engine.navigate
                if self._accepts_action_id(nav_fn):
                    effect=lambda:nav_fn(payload['url'], action_id=resolved_action_id)
                else:
                    effect=lambda:nav_fn(payload['url'])
            elif operation=='key' and type(payload) is dict and set(payload)=={'key'} and type(payload['key']) is str and payload['key'] and len(payload['key'])<=128 and '\x00' not in payload['key']:
                key_fn = binding['bound'].engine.key
                if self._accepts_action_id(key_fn):
                    effect=lambda:key_fn(payload['key'], action_id=resolved_action_id)
                else:
                    effect=lambda:key_fn(payload['key'])
            elif operation=='click' and type(payload) is dict and set(payload)=={'x','y'}:
                x,y=payload['x'],payload['y'];v=binding['viewport']
                if any(type(n) not in (int,float) or not math.isfinite(n) for n in (x,y)) or not 0<=x<v['width'] or not 0<=y<v['height']:raise _error(400,'BROWSER_BAD_REQUEST')
                click_fn = binding['bound'].engine.click
                if self._accepts_action_id(click_fn):
                    effect=lambda:click_fn(x,y,action_id=resolved_action_id)
                else:
                    effect=lambda:click_fn(x,y)
            elif operation=='download' and type(payload) is dict:
                if 'trigger' in payload and callable(payload['trigger']):
                    async def _do_trigger_download():
                        rec = await binding['bound'].engine.download_from_trigger(
                            payload['trigger'],
                            filename=payload.get('filename'),
                            timeout_ms=int(payload.get('timeout_ms', 30000)),
                        )
                        binding['downloads'].append(deepcopy(rec))
                        return rec
                    effect = _do_trigger_download
                elif _text(payload.get('filename')) and isinstance(payload.get('data'), (bytes, bytearray)):
                    async def _do_bytes_download():
                        rec = await binding['bound'].engine.save_download_bytes(
                            payload['filename'],
                            bytes(payload['data']),
                            source_origin=payload.get('source_origin', 'about:blank'),
                            mime_type=payload.get('mime_type', 'application/octet-stream'),
                        )
                        binding['downloads'].append(deepcopy(rec))
                        return rec
                    effect = _do_bytes_download
                else:
                    raise _error(400, 'BROWSER_BAD_REQUEST')
            else:raise _error(400,'BROWSER_BAD_REQUEST')
            denied=[False]
            paused=[False]
            receipt_probe = {'before_url': None, 'before_frame_sha256': None}
            track_receipt = operation in ('click', 'navigate', 'key')
            async def guarded():
                if self._unknown(binding):raise _error(503,'BROWSER_UNKNOWN')
                if self.handoffs.is_session_paused(session_id):
                    paused[0]=True
                    raise _error(409,'HANDOFF_REQUIRED')
                try:self._authorize(scope)
                except BrowserHostError:
                    denied[0]=True
                    raise
                self._check_binding_environment(binding, expected_environment_id=environment_id)
                if operation in ('click', 'key') and (
                        observation['scene'] != self._agent_scene(binding) or
                        observation['environment'] != binding.get('environment') or
                        self.clock() >= observation['deadline']):
                    raise _error(409, 'BROWSER_STALE')
                if track_receipt:
                    receipt_probe['before_url'], receipt_probe['before_frame_sha256'] = await self._probe_engine_state(
                        binding['bound'].engine,
                        allow_screenshot=not self.handoffs.is_screenshot_blocked(session_id),
                    )
                return await effect()
            binding.pop('agent_observation', None)
            observing = operation in ('observe', 'screenshot')
            try:
                result, value = await binding['bound']._execute(
                    'observe' if observing else 'input', reference['identity'], reference, guarded)
            except EnvironmentTransportError as exc:
                raise _error(exc.status, exc.code) from None
            if paused[0]:raise _error(409,'HANDOFF_REQUIRED')
            if denied[0]:raise _error(403,'BROWSER_DENIED')
            self._result(result)
            self._authorize(scope)
            if await self._inspect_wpe_cashier(binding):
                raise _error(409, 'HANDOFF_REQUIRED')
            if self.handoffs.is_session_paused(session_id):raise _error(409, 'HANDOFF_REQUIRED')
            latest = await binding['authority'].query()
            self._validate_current(binding, latest)
            self._authorize(scope)
            self._check_binding_environment(binding, expected_environment_id=environment_id)
            if self.handoffs.is_session_paused(session_id):raise _error(409, 'HANDOFF_REQUIRED')
            if getattr(binding['bound'].engine, 'commit_status', None) == 'UNKNOWN':
                raise _error(503, 'BROWSER_UNKNOWN')
            if self._unknown(binding) or latest['status'] == 'unknown':raise _error(503, 'BROWSER_UNKNOWN')
            if latest['session'] != result['session'] or latest['closed'] != result['closed']:
                raise _error(409, 'BROWSER_STALE')
            if observing:
                if operation == 'observe':
                    value = self._agent_observation(binding, value)
                else:
                    if type(value) is not bytes or not 33 <= len(value) <= 4 * 1024 * 1024:
                        raise _error(503, 'BROWSER_UNAVAILABLE')
                    scene, window = self._agent_scene(binding)
                    value = dict(mime_type='image/png', data_base64=base64.b64encode(value).decode('ascii'),
                                 scene_generation=scene, window_generation=window, viewport=dict(binding['viewport']))
                token = uuid.uuid4().hex
                binding['agent_observation'] = dict(id=token, reference=deepcopy(reference),
                    scene=self._agent_scene(binding), environment=binding.get('environment'),
                    deadline=self.clock() + 30)
                value['observation_id'] = token
            elif track_receipt:
                self.webrtc.notify_scene_dirty(binding)
                after_url, after_frame_sha256 = await self._probe_engine_state(
                    binding['bound'].engine,
                    allow_screenshot=not self.handoffs.is_screenshot_blocked(session_id),
                )
                scene_gen = getattr(binding['bound'].engine, 'scene_generation', None)
                value = {
                    'action_id': resolved_action_id,
                    'idempotency_key': resolved_idem_key,
                    'operation': operation,
                    'before_url': receipt_probe['before_url'],
                    'after_url': after_url,
                    'before_frame_sha256': receipt_probe['before_frame_sha256'],
                    'after_frame_sha256': after_frame_sha256,
                    'scene_generation': scene_gen if type(scene_gen) is int else None,
                    'confirmed': True,
                }
            return result,value

    async def unregister(self, *, principal, profile, session_id):
        """Close and reap a single session binding without affecting other concurrent sessions."""
        if not self._owner_loop():
            raise RuntimeError('owner_loop_required')
        scope = (principal, profile, session_id)
        binding = self._bindings.get(scope)
        if binding is None:
            return False
        async with binding['lock']:
            binding['closing'] = True
            await self.webrtc.close_binding(binding)
            for handle, row in list(self._handles.items()):
                if row['binding'] is binding:
                    if row.get('timer') is not None:
                        row['timer'].cancel()
                    self._disconnect_pointer_handle(row)
                    self._handles.pop(handle, None)
            try:
                value = binding['close']()
                if inspect.isawaitable(value):
                    value = await value
                if value is not None:
                    raise ValueError('unverifiable_close_result')
            except BaseException:
                binding['uncertain'].set()
                raise _error(503, 'BROWSER_UNKNOWN') from None
            self.streams.unbind_pointer(session_id, binding['pointer'])
            self._bindings.pop(scope, None)
            return True

    async def reconcile(self, *, principal, profile, session_id, reference, bound, authority):
        """Install an independently host-reconciled authority for the same engine.

        This trusted-only method does not inspect browser state or infer that an
        uncertain effect succeeded. The host must establish that state first.
        """
        if not self._owner_loop():raise RuntimeError('owner_loop_required')
        if self._closed or self._uncertain.is_set():raise _error(503,'BROWSER_UNKNOWN')
        reference=deepcopy(reference)
        scope=(principal,profile,session_id);binding=self._bindings.get(scope)
        if binding is None:raise _error(503,'BROWSER_UNAVAILABLE')
        async with binding['lock']:
            self._authorize(scope)
            old=await binding['authority'].query()
            self._validate_current(binding,old)
            if not binding['uncertain'].is_set() and old['status']!='unknown':
                raise ValueError('reconciliation_not_required')
            if (type(bound) is not BoundBrowserSession or type(authority) is not AtomicSessionAuthority or
                    bound.authority is not authority or bound.engine is not authority.engine or
                    bound.engine is not binding['bound'].engine or
                    bound._validate_request is not cb.validate_cb_operational_request or bound._validate_result is not cb.validate_cb_result or
                    authority._validate_request is not cb.validate_cb_operational_request or authority._validate_result is not cb.validate_cb_result or authority._version!=cb.CB_VERSION):
                raise ValueError('invalid_browser_binding')
            if any(other is not binding and (other['authority'] is authority or other['bound'].engine is bound.engine)
                   for other in self._bindings.values()):
                raise ValueError('duplicate_browser_binding')
            cb.validate_cb_operational_request(dict(operation='observe',actor=reference['identity'],session=reference,closed=False))
            current=await authority.query()
            self._authorize(scope)
            if (current!=dict(session=reference,closed=False,status='confirmed') or
                    any(reference[k]!=binding['reference'][k] or bound._identity[k]!=reference[k] for k in bound._identity) or
                    reference['generation']<old['session']['generation'] or reference['control_owner']!=reference['identity']):
                raise ValueError('invalid_reconciled_browser_state')
            verifier=self.reconcile_verifier
            if not callable(verifier):raise _error(503,'BROWSER_UNKNOWN')
            old_authority=binding['authority'];engine=binding['bound'].engine
            with binding['uncertainty_guard']:
                uncertainty_seq=binding['uncertainty_seq']
            try:
                verdict=verifier(scope=scope,old_reference=MappingProxyType(deepcopy(old['session'])),
                    proposed_reference=MappingProxyType(deepcopy(reference)),engine=engine,
                    old_authority=old_authority,new_authority=authority)
                if inspect.isawaitable(verdict):verdict=await verdict
            except asyncio.CancelledError:
                binding['uncertain'].set()
                raise
            except Exception:
                binding['uncertain'].set()
                raise _error(503,'BROWSER_UNKNOWN') from None
            if verdict is not True:
                binding['uncertain'].set()
                raise _error(503,'BROWSER_UNKNOWN')
            try:
                old_after=await old_authority.query()
                new_after=await authority.query()
                self._authorize(scope)
            except BaseException:
                binding['uncertain'].set()
                raise
            if (self._closed or self._uncertain.is_set() or binding['authority'] is not old_authority or
                    binding['bound'].authority is not old_authority or old_authority.engine is not engine or
                    binding['bound'].engine is not engine or bound.authority is not authority or
                    bound.engine is not engine or authority.engine is not engine or
                    any(bound._identity[k]!=reference[k] for k in bound._identity) or
                    bound._validate_request is not cb.validate_cb_operational_request or bound._validate_result is not cb.validate_cb_result or
                    authority._validate_request is not cb.validate_cb_operational_request or authority._validate_result is not cb.validate_cb_result or authority._version!=cb.CB_VERSION or
                    old_after!=old or new_after!=current):
                binding['uncertain'].set()
                raise _error(503,'BROWSER_UNKNOWN')
            with binding['uncertainty_guard']:
                if binding['uncertainty_seq']!=uncertainty_seq:
                    binding['uncertain'].set()
                    raise _error(503,'BROWSER_UNKNOWN')
                for handle,row in list(self._handles.items()):
                    if row['binding'] is binding:
                        self._disconnect_pointer_handle(row)
                        row['timer'].cancel();self._handles.pop(handle)
                binding['reference']=deepcopy(reference);binding['bound']=bound;binding['authority']=authority
                binding['uncertain'].clear()
            await self.webrtc.close_binding(binding)

    async def shutdown(self):
        if not self._owner_loop():raise RuntimeError('owner_loop_required')
        if self._shutdown_task is None:
            self._closed=True
            for row in tuple(self._handles.values()):
                row['timer'].cancel()
                self._disconnect_pointer_handle(row)
            self._shutdown_task=self.loop.create_task(self._shutdown_owned())
        try:
            result = await asyncio.shield(self._shutdown_task)
            if self._shutdown_cancelled or self._uncertain.is_set():
                raise _error(503,'BROWSER_UNKNOWN')
            return result
        except asyncio.CancelledError:
            self._shutdown_cancelled=True
            self._uncertain.set()
            raise

    async def _shutdown_owned(self):
        unknown=False
        await self.webrtc.close_all()
        for binding in self._bindings.values():
            async with binding['lock']:
                if binding['uncertain'].is_set():unknown=True
                if self._shutdown_cancelled:
                    binding['uncertain'].set();unknown=True
                    break
                binding['closing']=True
                try:
                    value=binding['close']()
                    if inspect.isawaitable(value):value=await value
                    if value is not None:raise ValueError('unverifiable_close_result')
                except asyncio.CancelledError:
                    binding['uncertain'].set();unknown=True
                except Exception:
                    binding['uncertain'].set();unknown=True
                if self._shutdown_cancelled:
                    binding['uncertain'].set();unknown=True
                if not binding['uncertain'].is_set():
                    for handle,row in list(self._handles.items()):
                        if row['binding'] is binding:self._handles.pop(handle)
                if self._shutdown_cancelled:break
        if unknown:
            self._uncertain.set()
            raise _error(503,'BROWSER_UNKNOWN')
