"""Explicit, process-scoped AI egress. No global proxy mutation or direct fallback.

With ASSISTHUB_AI_BACKEND=deepseek, OpenAI Responses requests addressed to
OPENAI_BASE_URL are translated by deepseek_bridge (callers unchanged)."""
import os
import base64
import math
import urllib.parse
import urllib.request

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

class ExplicitConnectProxy(urllib.request.ProxyHandler):
    """HTTPS CONNECT through the selected proxy even if ambient NO_PROXY matches."""
    def proxy_open(self,request,proxy,type_):
        if request.type!='https':
            raise RuntimeError('ai_https_required')
        p=urllib.parse.urlsplit(proxy)
        if p.scheme!='http':
            raise RuntimeError('only_http_connect_proxy_supported')
        if p.username is not None:
            credentials=urllib.parse.unquote(p.username)+':'+urllib.parse.unquote(p.password or '')
            request.add_header('Proxy-authorization','Basic '+base64.b64encode(credentials.encode()).decode())
        host=('['+p.hostname+']') if ':' in p.hostname else p.hostname
        request.set_proxy(host+':'+str(p.port),'http')
        # HTTPSHandler establishes CONNECT and validates destination TLS normally.
        return None

def validate_timeout(timeout):
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError('ai_timeout_must_be_positive_finite')
    return timeout


def configured_opener():
    """Build the process-local egress policy shared by both provider paths."""
    proxy=os.environ.get('ASSISTHUB_AI_PROXY_URL','')
    required=os.environ.get('ASSISTHUB_AI_PROXY_REQUIRED','false')=='true'
    if required and not proxy:
        raise RuntimeError('required_ai_proxy_missing')
    if proxy:
        parsed=urllib.parse.urlsplit(proxy)
        if parsed.scheme!='http' or not parsed.hostname or not parsed.port:
            raise RuntimeError('invalid_ai_proxy_configuration')
    # An empty explicit handler ignores ambient/system proxies.
    return urllib.request.build_opener(ExplicitConnectProxy({'https':proxy}) if proxy else urllib.request.ProxyHandler({}),NoRedirect)


class ModelOpener:
    def __init__(self):
        self.opener=configured_opener()
        self.proxy_configured=bool(os.environ.get('ASSISTHUB_AI_PROXY_URL',''))
        base=os.environ.get('OPENAI_BASE_URL','https://api.openai.com')
        self.allowed_host=urllib.parse.urlsplit(base).hostname
        from deepseek_bridge import bridge_from_env
        self.bridge=bridge_from_env(opener=self.opener.open)

    def open(self,request,timeout=60):
        timeout=validate_timeout(timeout)
        target=urllib.parse.urlsplit(request.full_url if hasattr(request,'full_url') else request)
        if target.scheme!='https' or target.hostname!=self.allowed_host or target.port not in (None,443):
            raise RuntimeError('ai_destination_not_allowed')
        if self.bridge is not None:
            if not self.bridge.handles(target.geturl()):
                raise RuntimeError('ai_endpoint_not_bridged')
            return self.bridge.open(request,timeout=timeout)
        return self.opener.open(request,timeout=timeout)

def open_model_request(request,timeout=60):
    return ModelOpener().open(request,timeout)
