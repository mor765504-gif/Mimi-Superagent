"""Host-local expiring URL tokens. Raw signed URLs are never durable receipts."""
from datetime import datetime,timezone
import threading
import uuid
from .contracts import safe_url, instant, require, LINK_TTL_SECONDS
from .retention import HostBinding, AuthorizationError

class EphemeralLocators:
    def __init__(self,binding,*,clock=None,max_entries=256):
        if not isinstance(binding,HostBinding) or type(max_entries) is not int or max_entries<=0:
            raise ValueError('locator_host_configuration_required')
        self.binding=binding; self.clock=clock or (lambda:datetime.now(timezone.utc))
        self.max_entries=max_entries; self._entries={}; self._lock=threading.RLock()
    def issue(self,url,expires_at):
        safe_url(url,ephemeral=True)
        end=instant(expires_at)
        require(0<(end-self.clock()).total_seconds()<=LINK_TTL_SECONDS,'locator_expiry_invalid')
        with self._lock:
            self.gc()
            if len(self._entries)>=self.max_entries: raise ValueError('locator_capacity')
            token='locator:'+uuid.uuid4().hex
            self._entries[token]=(url,end)
            return token
    def resolve(self,locator,*,binding):
        with self._lock:
            if binding!=self.binding or not isinstance(locator,str) or locator not in self._entries:
                raise AuthorizationError('locator_binding_or_token_invalid')
            url,end=self._entries[locator]
            if self.clock()>=end: raise AuthorizationError('locator_expired')
            return url
    def gc(self):
        with self._lock:
            expired=[key for key,(_,end) in self._entries.items() if self.clock()>=end]
            for key in expired: del self._entries[key]
            return len(expired)
