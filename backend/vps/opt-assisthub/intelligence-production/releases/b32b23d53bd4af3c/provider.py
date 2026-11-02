"""Responses-compatible model transport with explicit route guardrails."""
import json, os, socket, urllib.error, urllib.request
from ai_transport import ModelOpener
from contracts import PRIMARY,FALLBACK,SCHEMA,PROMPT,dumps
from compute_policy import LUNA,ASTRA,BudgetExceeded,route_for

def reject_constant(value): raise ValueError("non_finite_json_number")
class ProviderFailure(Exception):
    def __init__(self,code,retryable=False,attempts=None):
        super().__init__(code); self.retryable=retryable; self.attempts=attempts or []
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None
class Provider:
    def __init__(self,base_url=None,key=None,timeout=60,opener=None):
        self.base=(base_url or os.environ.get('OPENAI_BASE_URL','https://api.openai.com')).rstrip('/'); self.key=key or os.environ.get('OPENAI_API_KEY',''); self.timeout=timeout; self.open=opener or ModelOpener().open
        if not self.base.startswith('https://'): raise ValueError('HTTPS provider required')
        if not self.key: raise ValueError('OPENAI_API_KEY missing')
    def _body(self,payload,model,schema,prompt,max_output_tokens,route):
        return {'model':model,'store':False,'service_tier':'default','truncation':'disabled','reasoning':{'effort':'low'},'max_output_tokens':max_output_tokens,'input':[{'role':'system','content':prompt},{'role':'user','content':dumps(payload)}],'text':{'format':{'type':'json_schema','name':'assisthub_'+route,'strict':True,'schema':schema}}}
    def count_extraction_input(self,payload):
        counts={}
        for model in (PRIMARY,FALLBACK):
            body=self._body(payload,model,SCHEMA,PROMPT,route_for()['max_output_tokens'],'canonical_extraction')
            body={k:body[k] for k in ('model','input','text','reasoning')}
            req=urllib.request.Request(self.base+'/v1/responses/input_tokens',data=dumps(body).encode(),headers={'Authorization':'Bearer '+self.key,'Content-Type':'application/json'},method='POST')
            try:
                with self.open(req,timeout=self.timeout) as response:
                    raw=response.read(16385)
                if len(raw)>16384: raise ValueError('token_count_response_too_large')
                result=json.loads(raw,parse_constant=reject_constant)
                count=result.get('input_tokens')
                if type(count) is not int or count<0: raise ValueError('invalid_token_count')
                counts[model]=count
            except Exception:
                raise BudgetExceeded('exact_input_token_count_unavailable') from None
        return counts
    def _request(self,payload,model,schema,prompt,max_output_tokens,route):
        attempts=[]
        body=self._body(payload,model,schema,prompt,max_output_tokens,route)
        req=urllib.request.Request(self.base+'/v1/responses',data=dumps(body).encode(),headers={'Authorization':'Bearer '+self.key,'Content-Type':'application/json'},method='POST')
        try:
            with self.open(req,timeout=self.timeout) as response:
                raw=response.read(2_000_001)
                if len(raw)>2_000_000: raise ProviderFailure('response_too_large')
                result=json.loads(raw,parse_constant=reject_constant)
        except urllib.error.HTTPError as exc:
            attempts.append({'model':model,'outcome':'http_'+str(exc.code)}); raise ProviderFailure('http_'+str(exc.code),exc.code==429 or 500<=exc.code<=599,attempts) from None
        except (TimeoutError,socket.timeout):
            attempts.append({'model':model,'outcome':'timeout'}); raise ProviderFailure('timeout',True,attempts) from None
        except urllib.error.URLError as exc:
            timeout=isinstance(exc.reason,(TimeoutError,socket.timeout)); attempts.append({'model':model,'outcome':'timeout' if timeout else 'connection_error'}); raise ProviderFailure('timeout' if timeout else 'connection_error',timeout,attempts) from None
        except (ValueError,UnicodeError): raise ProviderFailure('invalid_provider_json',False,attempts) from None
        attempts.append({'model':model,'outcome':'success'})
        if result.get('status')!='completed': raise ProviderFailure('response_not_completed',False,attempts)
        content=[c for o in result.get('output',[]) for c in o.get('content',[])]
        if any(c.get('type')=='refusal' for c in content): raise ProviderFailure('refusal',False,attempts)
        text=result.get('output_text') or ''.join(c.get('text','') for c in content if c.get('type')=='output_text')
        try:
            extracted=json.loads(text,parse_constant=reject_constant)
            from jsonschema import Draft202012Validator; Draft202012Validator(schema).validate(extracted)
        except Exception: raise ProviderFailure('invalid_structured_output',False,attempts) from None
        actual=result.get('model')
        if actual and actual!=model and not actual.startswith(model+'-'): raise ProviderFailure('unexpected_provider_model',False,attempts)
        return extracted,{'model':model,'provider_model':actual,'response_id':result.get('id'),'attempts':attempts,'usage':result.get('usage',{}),'route':route}
    def extract(self,payload):
        attempts=[]
        for model in (PRIMARY,FALLBACK):
            try:
                result,meta=self._request(payload,model,SCHEMA,PROMPT,route_for()['max_output_tokens'],'canonical_extraction'); meta['attempts']=attempts+meta.get('attempts',[]); return result,meta
            except ProviderFailure as exc:
                attempts.extend(exc.attempts)
                if model==PRIMARY and exc.retryable: continue
                raise ProviderFailure(str(exc),exc.retryable,attempts) from None
        raise AssertionError('unreachable')
    def shadow_screen(self,payload):
        schema={'type':'object','properties':{'needs_formal_extraction':{'type':'boolean'},'complexity':{'type':'string','enum':['low','normal','high']},'reason':{'type':'string','maxLength':500}},'required':['needs_formal_extraction','complexity','reason'],'additionalProperties':False}
        return self._request(payload,LUNA,schema,'Classify whether immutable source facts need formal extraction. Return only the screening schema; do not infer authoritative fields.',800,'crawl_shadow_screen')
    def synthesize(self,payload,*,explicit=False):
        if not explicit: raise ValueError('astra_requires_explicit_complex_synthesis')
        schema={'type':'object','properties':{'summary':{'type':'string','maxLength':4000},'recommendations':{'type':'array','items':{'type':'string','maxLength':500},'maxItems':12}},'required':['summary','recommendations'],'additionalProperties':False}
        return self._request(payload,ASTRA,schema,'Synthesize the supplied evidence for an explicitly requested complex review. Do not execute actions or alter source facts.',3000,'complex_synthesis')
