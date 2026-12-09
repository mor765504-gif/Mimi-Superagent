"""Five-tool stdio bridge. Identity, request keys and materials come from ingress."""
import asyncio
import json
import os
import sys
from datetime import datetime,timezone
from assisthub_core.contracts import make_tool_response, NAMED_TOOLS
from assisthub_core.core_protocol import CoreClient,CoreError,CoreUnavailable
from .orchestrator import run_comparison,WorkerDeps
from .providers.registry import registry
from .providers.base import ProviderContext
from .promotions import Material,ImportContext,extract_promotion,validate_candidate

STR={'type':'string','minLength':1};INT={'type':'integer','minimum':1}
def obj(properties,required=()):return {'type':'object','properties':properties,'required':list(required),'additionalProperties':False}
def arr(item):return {'type':'array','items':item}
def enum(*values):return {'type':'string','enum':list(values)}
DATE=STR
WINDOW=obj({'airport':STR,'start':STR,'end':STR,'timezone':STR},('start','end','timezone'))
QUERY=obj({
 'origin_airports':arr(STR),'destination_airports':arr(STR),'outbound_dates':{'anyOf':[arr(DATE),obj({'start':DATE,'end':DATE},('start','end'))]},
 'return_dates':{'anyOf':[arr(DATE),obj({'start':DATE,'end':DATE},('start','end'))]},'adults':INT,'children_ages':arr({'type':'integer','minimum':2,'maximum':17}),
 'infants':{'type':'integer','minimum':0},'infant_seating':enum('lap','seat'),'cabin':enum('economy','premium_economy','business','first'),'max_stops':{'type':'integer','minimum':0,'maximum':5},
 'baggage_required':obj({'checked_weight_kg_per_adult':{'type':'integer','minimum':0},'checked_pieces_per_adult':{'type':'integer','minimum':0},'checked_weight_kg_per_child':{'type':'integer','minimum':0},'applies_to':enum('all_segments')}),
 'departure_windows':arr(WINDOW),'arrival_windows':arr(WINDOW),'allow_self_transfer':{'type':'boolean'},'preferred_currency':STR,'market':STR,'language':STR,
 'sales_channel':enum('web','app'),'budget':{'type':['integer','null'],'minimum':0},'sort_mode':enum('cash_now','effective_cost','convenience'),'user_timezone':STR,'provider_scope':arr(STR),'depth':enum('standard','deep')},('origin_airports','destination_airports','outbound_dates'))
CONDITION=obj({'currency':STR,'below_minor':INT,'renotify_minor':INT,'renotify_percent':INT,'allow_conditional':{'type':'boolean'}},('currency','below_minor'))
SCHEDULE=obj({'interval_hours':{'type':'integer','minimum':1,'maximum':168},'quiet_hours':arr(arr({'type':'integer','minimum':0,'maximum':23})),'timezone':STR},('interval_hours',))
WATCH_PROPS={'operation':enum('create','update','pause','resume','cancel','list'),'comparison_id':STR,'watch_id':STR,'condition':CONDITION,'schedule':SCHEDULE,'expires_at':STR,'expected_version':INT,'request_key':STR}
WATCH=obj(WATCH_PROPS,('operation',))
WATCH['oneOf']=[{'properties':{'operation':{'const':op}},'required':required} for op,required in [('create',['comparison_id','condition','schedule','expires_at','request_key']),('update',['watch_id','expected_version','request_key']),('pause',['watch_id','expected_version','request_key']),('resume',['watch_id','expected_version','request_key']),('cancel',['watch_id','expected_version','request_key']),('list',[])]]
WATCH['oneOf'][1]['anyOf']=[{'required':[k]} for k in ('condition','schedule','expires_at')]
TOOL_SPECS=[{'name':name,'description':description,'inputSchema':schema} for name,description,schema in [
 ('compare_flights','Create or reuse a flight comparison. Use trusted gateway request_key; defaults are shown. Search discovery is not a complete quote.',obj({'query':QUERY,'request_key':STR},('query','request_key'))),
 ('verify_flight_offer','Requote a selected offer without ordering. Login/checkout gaps remain explicit.',obj({'comparison_id':STR,'offer_id':STR,'expected_offer_version':INT,'payment_profile_ref':{'type':['string','null']},'request_key':STR},('comparison_id','offer_id','expected_offer_version','request_key'))),
 ('import_travel_offer','Import user-authorized material handle; saves candidates, does not confirm personal eligibility.',obj({'material_ref':STR,'material_type':enum('text','url','image','forwarded_message'),'comparison_id':{'type':['string','null']},'request_key':STR},('material_ref','material_type','request_key'))),
 ('manage_flight_watch','Only create a watch when explicitly requested. Durable applied receipt required before claiming success.',WATCH),
 ('get_flight_comparison','summary = top 10 offers, one row each, cheapest display fare first within each tier. offers = the same rows paged (offset from 0, limit 1..20, default 15); follow next_page to read ALL saved offers, no file tools needed. offer + offer_id = one offer in full. fare is the display price, not a confirmed total. sources separates the historical catalog from current query statuses.',obj({'comparison_id':{'type':['string','null']},'view':enum('summary','offers','offer','coverage','promotions','history','sources'),'offer_id':STR,'offset':{'type':'integer','minimum':0},'limit':{'type':'integer','minimum':1,'maximum':20},'expected_revision':INT},()))]]

def _validate(value,schema):
    if 'anyOf' in schema:
        if not any(_matches(value,s) for s in schema['anyOf']):raise ValueError('schema_anyOf')
    if 'oneOf' in schema:
        if sum(_matches(value,s) for s in schema['oneOf'])!=1:raise ValueError('schema_oneOf')
    if 'const' in schema and value!=schema['const']:raise ValueError('schema_const')
    if 'enum' in schema and value not in schema['enum']:raise ValueError('schema_enum')
    types=schema.get('type');types=[types] if isinstance(types,str) else types
    if types:
        matches={'string':isinstance(value,str),'integer':type(value) is int,'object':isinstance(value,dict),'array':isinstance(value,list),'boolean':type(value) is bool,'null':value is None}
        if not any(matches.get(t,False) for t in types):raise ValueError('schema_type')
    if isinstance(value,dict):
        if any(k not in value for k in schema.get('required',[])):raise ValueError('schema_required')
        properties=schema.get('properties',{})
        if schema.get('additionalProperties') is False and set(value)-set(properties):raise ValueError('schema_extra_properties')
        for k,v in value.items():
            if k in properties:_validate(v,properties[k])
    if isinstance(value,list) and 'items' in schema:
        for item in value:_validate(item,schema['items'])
    if isinstance(value,str) and len(value)<schema.get('minLength',0):raise ValueError('schema_minLength')
    if type(value) is int and (value<schema.get('minimum',value) or value>schema.get('maximum',value)):raise ValueError('schema_range')
def _matches(value,schema):
    try:_validate(value,schema);return True
    except ValueError:return False

FIND_PROMOTIONS_SPEC = {'name': 'find_travel_promotions',
    'description': 'Find candidate promotions for an existing comparison. Eligibility remains unknown.',
    'inputSchema': obj({'comparison_id': STR, 'query': {'type': 'string'}, 'request_key': STR}, ('comparison_id', 'request_key'))}

def validate_arguments(name,args,specs=None):
    spec=next((t for t in (TOOL_SPECS if specs is None else specs) if t['name']==name),None)
    if spec is None:raise ValueError('unknown_tool')
    _validate(args,spec['inputSchema'])

class FlightTools:
    def __init__(self,client,providers=None,run_workers=True,lark=None,promotion_service=None,extraction_executor=None,promotion_flags=None,promotion_fetcher=None,fx=None):
        self.promotion_fetcher=promotion_fetcher;self.fx=fx
        self.client=client;self.providers=providers if providers is not None else registry();self.run_workers=run_workers;self.lark=lark
        # promotion_service is a remote PromotionFinder facade, never a local DB service.
        self.promotion_service=promotion_service
        from .intelligence import Flags
        self.extraction_executor=extraction_executor
        self.promotion_flags=promotion_flags or Flags()
    def tool_specs(self):
        service=self.promotion_service
        enabled=service is not None and service.flags.find and service.readiness.ready and 'find_travel_promotions' in NAMED_TOOLS
        return TOOL_SPECS + ([FIND_PROMOTIONS_SPEC] if enabled else [])
    def call(self,name,args):
        if name=='find_travel_promotions' and not any(s['name']==name for s in self.tool_specs()):
            raise ValueError('unknown_tool')
        now=datetime.now(timezone.utc).isoformat()
        try:
            validate_arguments(name,args,self.tool_specs())
            if name=='find_travel_promotions':
                from .intelligence import public_result
                data=public_result(self.promotion_service.find(args))
                return make_tool_response(name,'ok' if data.get('status')=='ok' else 'unknown',now,data=data)
            if name!='get_flight_comparison' and not(name=='manage_flight_watch' and args.get('operation')=='list'):
                self.client.travel('authorize_tool',{'tool':name,'arguments':args})
            if name=='compare_flights':
                data=self.client.travel('start_comparison',args)
                if self.run_workers:data=asyncio.run(run_comparison(data,WorkerDeps(self.client,self.providers,promotion_fetcher=self.promotion_fetcher)))
            elif name=='get_flight_comparison':
                data=self.client.travel('read_comparison',args)
                if args.get('view')=='sources':
                    from .providers.registry import catalog_view
                    data['sources']=catalog_view(data)
                    if data.get('status')=='missing':data.update(status='catalog_only',comparison_status='missing')
            elif name=='manage_flight_watch':data=self.client.travel('manage_watch',args)
            elif name=='import_travel_offer':
                material=self.client.travel('resolve_material',{'material_ref':args['material_ref']})
                if material['kind']!=args['material_type']:raise ValueError('material_type_mismatch')
                acquired=Material(material['material_ref'],material['kind'],material['content'])
                context=ImportContext(datetime.now(timezone.utc))
                if self.promotion_flags.extract and acquired.kind in ('text','forwarded_message') and len(acquired.content)<=12000:
                    from .intelligence import extract
                    candidate=extract(acquired,context,self.extraction_executor,self.promotion_flags)
                else:
                    candidate=extract_promotion(acquired,context)
                candidate=validate_candidate(candidate)
                data=self.client.travel('import_promotion',dict(args,candidate=candidate))
                from .intelligence import public_import_result
                data=public_import_result(data)
            else:data=asyncio.run(self.verify(args))
            if self.lark and name in ('compare_flights','verify_flight_offer'):
                from .delivery import deliver
                snapshot=data if name=='compare_flights' else self.client.travel('read_comparison',{'comparison_id':args['comparison_id']})
                data['card_delivery']=deliver(self.client,self.lark,snapshot)
            state='unknown' if data.get('execution_status') in ('unknown','failed','partial') else 'ok'
            if data.get('status') in ('queued','running','partial','missing','login_required','challenge_required','unsupported','parse_error','access_unavailable') or data.get('kind')=='unparsed_material':state='unknown'
            if name in ('compare_flights','get_flight_comparison'):
                from .presentation import compact_comparison
                rates=self.fx.rates({o.get('currency') for o in data.get('offers') or []}) if self.fx else None
                data=compact_comparison(data,args if name=='get_flight_comparison' else {'view':'summary'},rates)
            return make_tool_response(name,state,now,data=data)
        except (ValueError,KeyError,CoreError,CoreUnavailable) as exc:
            # Only structured codes, never remote response text, paths or tokens.
            code=str(exc).split(': ',1)[-1] if isinstance(exc,CoreError) and exc.code=='BAD_REQUEST' else type(exc).__name__
            return make_tool_response(name,'unavailable',now,error={'code':code})
    async def verify(self,args,lease=None):
        prepared=self.client.travel('prepare_verify',args)
        if prepared.get('completed'):return prepared['completed']
        lease=lease or self.client.travel('lease_job',{'comparison_id':args['comparison_id']})
        if not lease:return {'status':'queued','required_user_action':None}
        provider=self.providers.get(prepared['offer']['provider_id']);resources=[]
        try:
            if not provider:observation={'status':'unsupported','required_user_action':'provider_unavailable'}
            else:
                resource='browser' if provider.capabilities().get('access_mode')=='public_browser' else 'http:0'
                if not self.client.travel('acquire_resource',dict(lease,resource=resource))['acquired']:observation={'status':'access_unavailable','required_user_action':'resource_busy'}
                else:
                    resources.append(resource)
                    try:observation=await asyncio.wait_for(provider.quote(prepared['offer'],ProviderContext(timeout_s=45)),45)
                    except asyncio.TimeoutError:observation={'status':'timeout','required_user_action':'try_again_later'}
            return self.client.travel('record_verification',dict(lease,**args,observation=observation))
        finally:
            for resource in resources:self.client.travel('release_resource',dict(lease,resource=resource))

def dispatch(request,tools):
    if not isinstance(request,dict):
        return {'jsonrpc':'2.0','id':None,'error':{'code':-32600,'message':'Invalid request'}}
    if 'id' not in request:
        return None
    method=request.get('method');params=request.get('params',{});rid=request.get('id')
    if not isinstance(method,str):
        return {'jsonrpc':'2.0','id':rid,'error':{'code':-32600,'message':'Invalid request'}}
    if not isinstance(params,dict):
        return {'jsonrpc':'2.0','id':rid,'error':{'code':-32602,'message':'Invalid params'}}
    if method=='initialize':result={'protocolVersion':'2025-03-26','capabilities':{'tools':{}},'serverInfo':{'name':'flight-compare','version':'1.0.0'}}
    elif method=='tools/list':result={'tools':tools.tool_specs()}
    elif method=='tools/call':
        if not isinstance(params.get('arguments',{}),dict):
            return {'jsonrpc':'2.0','id':rid,'error':{'code':-32602,'message':'Invalid params'}}
        if not isinstance(params.get('name'),str) or params['name'] not in {spec['name'] for spec in tools.tool_specs()}:
            return {'jsonrpc':'2.0','id':rid,'error':{'code':-32602,'message':'Unknown tool'}}
        response=tools.call(params.get('name'),params.get('arguments',{}));result={'content':[{'type':'text','text':json.dumps(response,ensure_ascii=False)}],'isError':response['status']=='unavailable'}
    elif method=='ping':result={}
    else:return {'jsonrpc':'2.0','id':rid,'error':{'code':-32601,'message':'Unknown method'}}
    return {'jsonrpc':'2.0','id':rid,'result':result}

def main():
    path=os.environ.get('ASSISTHUB_CORE_SOCKET')
    if not path:raise SystemExit('ASSISTHUB_CORE_SOCKET is required')
    from .worker import lark_from_env
    from .intelligence import Flags, RemotePromotionFinder
    client=CoreClient(path)
    flags=Flags(find=os.environ.get('FRUGAL_PROMOTION_FIND_ENABLED')=='true')
    from .fx import BocRates
    tools=FlightTools(client,lark=lark_from_env(),
                      promotion_service=RemotePromotionFinder(client,flags=flags),fx=BocRates())
    for line in sys.stdin:
        try:result=dispatch(json.loads(line),tools)
        except Exception:result={'jsonrpc':'2.0','id':None,'error':{'code':-32600,'message':'Invalid request'}}
        if result:print(json.dumps(result,ensure_ascii=False),flush=True)
if __name__=='__main__':main()
