"""Public-page-first Douyin acquisition with a per-invocation normal guest.

No browser, proxy, personal cookie, fake identity, placeholder Argus header or
403 refresh is implemented. Networking inherits the shared pinned transport.
"""
from dataclasses import dataclass,field
from email.utils import parsedate_to_datetime
from http.cookies import SimpleCookie,CookieError
import hashlib
import json
import re
import time
from urllib.parse import unquote,urlsplit

from .contracts import safe_url
from .fetch import PinnedHTTPTransport,VerifiedStage,FetchError
from .douyin_signing import USER_AGENT,DETAIL_URL,sign_detail

_GUEST_NAMES=frozenset(('ttwid','UIFID_TEMP','s_v_web_id'))

class DouyinError(ValueError):
    """Only finite, non-secret reasons are exposed."""
    pass


def _origin(url):
    try:
        parsed=safe_url(url,ephemeral=True)
        return parsed.scheme=='https' and parsed.hostname=='www.douyin.com' and parsed.port in (None,443)
    except (ValueError,TypeError):return False


def source_url(url):
    try:
        parsed=safe_url(url)
        if parsed.scheme!='https' or parsed.port not in (None,443):return None
        if parsed.hostname in ('www.douyin.com','douyin.com'):
            match=re.fullmatch(r'/(?:video|note)/([0-9]{1,32})/?',parsed.path)
        elif parsed.hostname in ('www.iesdouyin.com','iesdouyin.com'):
            match=re.fullmatch(r'/share/(?:video|note)/([0-9]{1,32})/?',parsed.path)
        elif parsed.hostname=='v.douyin.com':
            return (url,None) if re.fullmatch(r'/[A-Za-z0-9_-]{1,64}/?',parsed.path) else None
        else:return None
        return (url,match[1]) if match else None
    except (ValueError,TypeError):return None


@dataclass(frozen=True)
class PageInspection:
    source_id: object
    detail: object=field(repr=False)
    reason: object=None
    sha256: object=None


def confirm_public_detail(payload,source_id):
    from .providers.douyin import _detail
    try:item=_detail(payload)
    except ValueError:raise DouyinError('schema_unknown') from None
    if item.get('aweme_id')!=source_id:raise DouyinError('source_id_mismatch')
    status=item.get('status')
    if not isinstance(status,dict) or type(status.get('private_status')) is not int:
        raise DouyinError('access_unknown')
    if status['private_status']!=0 or status.get('is_private') is True:
        raise DouyinError('private')
    if type(status.get('is_private')) is not bool:
        raise DouyinError('access_unknown')
    if status.get('is_delete') is True:raise DouyinError('deleted')
    if type(status.get('is_delete')) is not bool:
        raise DouyinError('availability_unknown')
    if (status.get('is_prohibited') is True or status.get('in_reviewing') is True
            or status.get('self_see') is True or status.get('part_see',0)!=0):
        raise DouyinError('access_unknown')
    if not isinstance(item.get('video'),dict) and not isinstance(item.get('images'),list):
        raise DouyinError('media_unknown')
    return item


def inspect_page(body,source_id):
    from .providers.douyin import _Scripts,_DECODER,_native_payload,_page_identity
    if type(body) is not bytes or len(body)>2*1024*1024:raise DouyinError('page_invalid')
    try:
        text=body.decode('utf-8-sig');hint=_page_identity(text)
        if hint is not None and hint!=source_id:raise DouyinError('source_id_mismatch')
        payload=_native_payload(text)
        if payload is None:
            scripts=_Scripts();scripts.feed(text);scripts.close();found=[]
            def walk(value):
                if isinstance(value,dict):
                    if 'aweme_detail' in value or 'item_list' in value:found.append(value)
                    for child in value.values():walk(child)
                elif isinstance(value,list):
                    for child in value:walk(child)
            for raw in scripts.render_data:walk(_DECODER.decode(unquote(raw)))
            if len(found)>1:raise DouyinError('ambiguous_payload')
            payload=found[0] if found else None
        detail=confirm_public_detail(payload,source_id) if payload is not None else None
        return PageInspection(source_id if hint is not None or detail is not None else None,detail,
            None if detail is not None else 'page_missing_detail',hashlib.sha256(body).hexdigest())
    except DouyinError:raise
    except (ValueError,UnicodeError,RecursionError):raise DouyinError('schema_unknown') from None


class DouyinGuest:
    """Normal response-only allowlisted cookies; never constructed from user input."""
    def __init__(self):
        self._cookies={};self._signed_url=None;self._signed_headers={};self._observations=[];self._sequence=0
    def __repr__(self):return 'DouyinGuest(values=private)'
    def __enter__(self):return self
    def __exit__(self,*args):self.clear()
    def clear(self):
        self._cookies.clear();self._signed_url=None;self._signed_headers.clear();self._observations.clear();self._sequence=0
    def presence(self):return sorted({key[2] for key in self._cookies})
    def observations(self):return [dict(item) for item in self._observations]
    def observations_for(self,url):
        result=self.observations();active={item[0] for item in self._selected_for(url).values()}
        for identity,(_,_,expires,_) in self._cookies.items():
            domain,path,name=identity
            if identity not in active:
                reason=('origin_not_allowed' if not _origin(url) else
                        'expired' if expires is not None and expires<=time.time() else
                        'path_scope_mismatch' if not self._path_matches(urlsplit(url).path or '/',path) else
                        'less_specific_instance')
                result.append(dict(name=name,decision='not_sent',reason=reason))
        return result
    def _record(self,name,decision,reason):
        # Names are bounded tokens; never store a raw header, value or parser error.
        if type(name) is not str or re.fullmatch(r'[A-Za-z0-9_-]{1,128}',name) is None:name=None
        if len(self._observations)<128:
            self._observations.append(dict(name=name,decision=decision,reason=reason))
    def observe(self,url,response):
        if not _origin(url) or response.status!=200:return
        raw=getattr(response,'header_fields',None)
        if raw is None:
            raw=response.response.getheaders() if hasattr(response,'response') else None
        if raw is None:
            self._record(None,'unknown','native_header_list_unavailable');return
        if sum(len(k)+len(v) for k,v in raw)>65536:raise DouyinError('headers_too_large')
        present=False
        for key,value in raw:
            if key.lower()!='set-cookie':continue
            present=True;parsed=SimpleCookie()
            try:parsed.load(value)
            except CookieError:
                self._record(None,'rejected','parse_invalid');continue
            if not parsed:self._record(None,'rejected','parse_invalid')
            for name,morsel in parsed.items():
                if name not in _GUEST_NAMES:
                    self._record(name,'rejected','name_not_allowed');continue
                domain=morsel['domain'].lower().lstrip('.')
                if domain not in ('douyin.com','www.douyin.com'):
                    self._record(name,'rejected','domain_not_allowed');continue
                if not morsel['secure']:
                    self._record(name,'rejected','secure_required');continue
                path=morsel['path']
                if not path.startswith('/') or any(ord(c)<32 or ord(c)==127 for c in path):
                    self._record(name,'rejected','path_invalid');continue
                identity=(domain,path,name)
                expires=None
                if morsel['max-age']:
                    try:age=int(morsel['max-age'])
                    except ValueError:
                        self._record(name,'rejected','expiry_invalid');continue
                    if age<=0:
                        self._cookies.pop(identity,None);self._record(name,'rejected','expired');continue
                    try:expires=time.time()+age
                    except OverflowError:
                        self._record(name,'rejected','expiry_invalid');continue
                elif morsel['expires']:
                    try:expires=parsedate_to_datetime(morsel['expires']).timestamp()
                    except (ValueError,TypeError,OverflowError):
                        self._record(name,'rejected','expiry_invalid');continue
                    if expires<=time.time():
                        self._cookies.pop(identity,None);self._record(name,'rejected','expired');continue
                # Empty values are valid expiry/deletion instructions. Only a
                # surviving, non-deletion identity needs a usable value.
                val=morsel.value
                if not val or not val.isascii() or any(ord(c)<32 or ord(c)==127 for c in val):
                    self._record(name,'rejected','value_invalid');continue
                if len(val)>4096:raise DouyinError('cookie_too_large')
                previous=self._cookies.get(identity)
                order=previous[3] if previous is not None else self._sequence
                self._sequence+=1
                self._cookies[identity]=(val,morsel.coded_value,expires,order)
                self._record(name,'accepted','native_cookie_valid')
        if not present:self._record(None,'absent','set_cookie_not_present')
    @staticmethod
    def _path_matches(request_path,cookie_path):
        return request_path==cookie_path or (request_path.startswith(cookie_path)
            and (cookie_path.endswith('/') or request_path[len(cookie_path):].startswith('/')))
    def _selected_for(self,url):
        """One instance/name: longest RFC-matching path, then specific domain.

        Same-key replacement preserves creation order. Domain specificity and
        earliest creation break ties, avoiding duplicate ambiguous name values.
        Both Cookie serialization and native signing consume this selection.
        """
        if not _origin(url):return {}
        path=urlsplit(url).path or '/';result={}
        for identity,data in self._cookies.items():
            domain,cookie_path,name=identity;val,coded,expires,order=data
            if expires is not None and expires<=time.time():continue
            if not self._path_matches(path,cookie_path):continue
            previous=result.get(name)
            rank=(len(cookie_path),len(domain),-order)
            if previous is None or rank>(len(previous[0][1]),len(previous[0][0]),-previous[1][3]):
                result[name]=(identity,data)
        return result
    def cookie_values_for(self,url):
        return {name:item[1][0] for name,item in self._selected_for(url).items()}
    def bind_signed(self,url,headers):
        if not _origin(url) or urlsplit(url).path!=urlsplit(DETAIL_URL).path:
            raise DouyinError('signed_origin_invalid')
        self._signed_url=url;self._signed_headers=dict(headers)
    def request_headers(self,url):
        if not _origin(url):return {}
        result={'User-Agent':USER_AGENT}
        active=self._selected_for(url)
        if active:
            result['Cookie']='; '.join(name+'='+active[name][1][1] for name in sorted(active))
        if url==self._signed_url:
            selected=active.get('UIFID_TEMP')
            if selected is None or self._signed_headers.get('uifid')!=selected[1][0]:
                raise DouyinError('guest_signature_mismatch')
            result.update(self._signed_headers)
        return result


class DouyinGuestTransport(PinnedHTTPTransport):
    """D013: inherits current shared connection/pin/TLS/deadline/EOF behavior."""
    def __init__(self,guest,timeout=20):super().__init__(timeout);self.guest=guest;self.last_url=None
    def request_headers(self,url):return self.guest.request_headers(url)
    def open(self,url,addresses,*,deadline=None):
        if not callable(getattr(PinnedHTTPTransport,'request_headers',None)):
            raise DouyinError('guest_headers_port_unavailable')
        response=super().open(url,addresses,deadline=deadline)
        self.last_url=url
        try:self.guest.observe(url,response)
        except Exception:
            response.close();raise
        return response
    def open_with_deadline(self,url,addresses,*,deadline=None):return self.open(url,addresses,deadline=deadline)

@dataclass(frozen=True)
class DouyinRecord:
    source_id: str
    canonical_url: str
    snapshot_sha256: str
    source_stage: str
    detail: object=field(repr=False)
    capture: VerifiedStage | None=field(default=None,repr=False)


class DouyinBackend:
    """Existing SecureFetcher ports, one normal guest, one optional detail GET."""
    def __init__(self,fetcher,*,transport_factory=DouyinGuestTransport,retain_capture=False):
        from .fetch import SecureFetcher
        if not isinstance(fetcher,SecureFetcher):raise ValueError('douyin_fetcher_required')
        if type(retain_capture) is not bool:raise ValueError('douyin_capture_option_invalid')
        self.fetcher=fetcher;self.transport_factory=transport_factory;self.phases=[]
        self.last_record=None
        self.retain_capture=retain_capture;self._pending=[];self._latest_capture=None
    def cancel_captures(self):
        for stage in tuple(self._pending):
            try:self.fetcher.discard(stage)
            except FetchError:continue  # Never delete changed or uncertain files.
            self._pending.remove(stage)
    def transfer_capture(self,stage):
        if stage not in self._pending:raise DouyinError('capture_not_owned')
        self.fetcher._check_deadline();self.fetcher.verify(stage)
        self._pending.remove(stage)
    def _body(self,fetcher,url,mime):
        from .contracts import Candidate
        from datetime import timedelta
        if fetcher.deadline is None or time.monotonic()>=fetcher.deadline:
            raise DouyinError('request_deadline')
        candidate=Candidate('douyin-internal','web',mime,None,'locator:douyin-internal',
            (fetcher.clock()+timedelta(minutes=30)).isoformat())
        stage=fetcher.fetch(candidate,url,allowed_hosts={'www.douyin.com','douyin.com',
            'v.douyin.com','iesdouyin.com','www.iesdouyin.com'})
        retained=False
        try:
            fetcher.verify(stage)
            root_fd=fetcher._root_fd()
            import os,stat
            from .fetch import fingerprint
            try:
                fd=os.open(stage.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=root_fd)
                with os.fdopen(fd,'rb') as stream:
                    before=os.fstat(stream.fileno())
                    if not stat.S_ISREG(before.st_mode) or fingerprint(before)!=stage.fingerprint:
                        raise DouyinError('staged_file_changed')
                    body=stream.read(2*1024*1024+1)
                    if fingerprint(os.fstat(stream.fileno()))!=stage.fingerprint:
                        raise DouyinError('staged_file_changed')
                if len(body)!=stage.bytes or len(body)>2*1024*1024 or hashlib.sha256(body).hexdigest()!=stage.sha256:
                    raise DouyinError('staged_file_changed')
                fetcher.verify(stage)
                if self.retain_capture:
                    self._pending.append(stage);self._latest_capture=stage;retained=True
                return body,stage.sha256
            finally:os.close(root_fd)
        finally:
            if not retained:fetcher.discard(stage)
    def resolve(self,url):
        self.cancel_captures()
        if self._pending:raise DouyinError('capture_cleanup_uncertain')
        try:return self._resolve(url)
        except BaseException:
            self.cancel_captures();raise
    def _resolve(self,url):
        from .fetch import SecureFetcher
        self.phases=[];self.last_record=None
        selected=source_url(url)
        if selected is None:raise DouyinError('unsupported_url')
        source_id=selected[1]
        if self.transport_factory is DouyinGuestTransport and type(self.fetcher.transport) is not PinnedHTTPTransport:
            raise DouyinError('custom_transport_requires_host_factory')
        with DouyinGuest() as guest:
            import os
            os.close(self.fetcher._root_fd())
            transport=self.transport_factory(guest)
            page_fetcher=SecureFetcher(self.fetcher.root,resolver=self.fetcher.resolver, fake_ip_range=getattr(self.fetcher, 'fake_ip_range', None),transport=transport,
                clock=self.fetcher.clock,max_bytes=min(self.fetcher.max_bytes,2*1024*1024),
                max_redirects=self.fetcher.max_redirects,deadline=self.fetcher.deadline,cancel_event=self.fetcher.cancel_event)
            # Cloning policy must not turn a replaced pathname into a newly
            # trusted directory. Every child read/write retains the host inode.
            page_fetcher.root_identity=self.fetcher.root_identity
            os.close(page_fetcher._root_fd())
            body,digest=self._body(page_fetcher,url,'text/html')
            if source_id is None:
                final=source_url(getattr(transport,'last_url',None))
                source_id=final[1] if final is not None else None
                if source_id is None:
                    from .providers.douyin import _page_identity
                    try:source_id=_page_identity(body.decode('utf-8-sig'))
                    except (ValueError,UnicodeError):raise DouyinError('source_id_unknown') from None
                if source_id is None:raise DouyinError('source_id_unknown')
            page=inspect_page(body,source_id)
            if self.retain_capture:
                final=source_url(self._latest_capture.effective_url)
                if final is None or final[1] is not None and final[1]!=source_id:
                    raise DouyinError('source_id_mismatch')
            self.fetcher._check_deadline()
            self.phases.append(dict(backend='douyin',phase='page',status='ok',bytes=len(body),sha256=digest,
                                    detail_present=page.detail is not None))
            detail=page.detail;source_stage='page'
            if detail is None:
                values=guest.cookie_values_for(DETAIL_URL)
                self.phases.append(dict(backend='douyin',phase='guest',status='ok' if 'UIFID_TEMP' in values else 'unavailable',
                                        fields=sorted(values),cookie_rules=guest.observations_for(DETAIL_URL)))
                query,headers=sign_detail(source_id,values)
                signed_url=DETAIL_URL+'?'+query
                guest.bind_signed(signed_url,headers)
                # Exactly one request. A refusal propagates and clears the jar;
                # there is no refresh, identity fallback, browser or retry path.
                body,digest=self._body(page_fetcher,signed_url,'application/json')
                try:
                    from .providers.douyin import _DECODER
                    payload=_DECODER.decode(body.decode('utf-8-sig'))
                except (ValueError,UnicodeError):raise DouyinError('schema_unknown') from None
                if isinstance(payload,dict) and (payload.get('captcha') or payload.get('verify_page') or payload.get('verify_center_decision_conf')):
                    raise DouyinError('challenge_required')
                detail=confirm_public_detail(payload,source_id);source_stage='detail'
                if self.retain_capture:
                    from urllib.parse import parse_qs
                    final=safe_url(self._latest_capture.effective_url,ephemeral=True)
                    if (not _origin(self._latest_capture.effective_url)
                            or final.path.rstrip('/')!=urlsplit(DETAIL_URL).path.rstrip('/')
                            or parse_qs(final.query).get('aweme_id')!=[source_id]):
                        raise DouyinError('source_id_mismatch')
                self.fetcher._check_deadline()
                self.phases.append(dict(backend='douyin',phase='detail',status='ok',bytes=len(body),sha256=digest,
                                        source_id_match=True))
            kind='note' if isinstance(detail.get('images'),list) and detail['images'] else 'video'
            self.fetcher._check_deadline()
            capture=self._latest_capture if self.retain_capture else None
            for stage in tuple(self._pending):
                if stage!=capture:
                    self.fetcher.discard(stage);self._pending.remove(stage)
            self.last_record=DouyinRecord(source_id,f'https://www.douyin.com/{kind}/{source_id}',digest,source_stage,detail,capture)
            return self.last_record
