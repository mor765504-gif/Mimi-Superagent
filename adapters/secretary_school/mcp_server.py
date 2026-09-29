"""Worker MCP stdio and embeddable trusted-gateway bridge.

The CLI never reads a host socket or an enrollment key from configuration.
Authenticated request-local grants and a configured P2 runner are injected by
an integration host; absent dependencies fail closed before claiming work.
"""
import asyncio
import json
import os
import sys

from assisthub_core.core_protocol import CoreError
from .core_port import LearningCorePort
from .service import SchoolService

from assisthub_core.learning.contracts import LearningError, require

STR={'type':'string','minLength':1}


def schema(properties, required=()):
    return {'type':'object','properties':properties,'required':list(required),'additionalProperties':False}


TOOLS={
    'enroll_learning_book': schema({}),
    'study_book': schema({'enrollment_id':STR,'resume':{'type':'boolean'},'unit_ref':STR,
                         'batch_limit':{'type':'integer','minimum':1,'maximum':3}},['enrollment_id']),
    'get_learning_progress': schema({'enrollment_id':STR},['enrollment_id']),
    'query_learned_material': schema({'query':STR,'enrollment_ids':{'type':'array','items':STR},
                                     'limit':{'type':'integer','minimum':1,'maximum':50}},['query']),
    'manage_learning': schema({'enrollment_id':STR,'operation':{'type':'string','enum':['pause','resume','revoke']}},['enrollment_id','operation']),
}


def _validate(spec, value):
    kind=spec['type']
    require((kind=='object' and isinstance(value,dict)) or (kind=='string' and isinstance(value,str)) or
            (kind=='integer' and type(value) is int) or (kind=='boolean' and type(value) is bool) or
            (kind=='array' and isinstance(value,list)), 'invalid_arguments')
    if kind=='object':
        require(set(spec.get('required',[]))<=set(value)<=set(spec['properties']), 'invalid_arguments')
        for key,item in value.items(): _validate(spec['properties'][key],item)
    elif kind=='array':
        require(len(value)<=100,'too_many_arguments')
        for item in value: _validate(spec['items'],item)
    elif kind=='string': require(0<len(value)<=2000,'invalid_text_argument')
    elif kind=='integer': require(spec.get('minimum',value)<=value<=spec.get('maximum',value),'invalid_integer_argument')
    if 'enum' in spec: require(value in spec['enum'],'invalid_enum_argument')


def public_progress(data):
    # Usage refs are for Core/P2 auditing, not identifiers users must copy.
    result = {k:v for k,v in data.items() if k not in ('usage_refs','last_errors')}
    result['last_errors'] = ['learning_execution_incomplete'] if data.get('last_errors') else []
    return result


class Bridge:
    def __init__(self, service, enrollment_key=None):
        self.service=service
        self.enrollment_key=enrollment_key

    async def call_tool(self,name,args):
        try:
            require(name in TOOLS,'unknown_school_tool')
            _validate(TOOLS[name],args)
            if name=='enroll_learning_book':
                require(self.enrollment_key is not None,'trusted_ingress_required')
                key=self.enrollment_key()
                require(isinstance(key,str) and bool(key),'trusted_ingress_required')
                data=public_progress(self.service.core.call('enroll',{'request_key':key}))
            elif name=='study_book':
                data=await self.service.study(**args)
                data['progress']=public_progress(data['progress'])
                return {'status':data['status'],'data':data}
            elif name=='get_learning_progress':
                data=public_progress(self.service.core.call('read_enrollment',args))
            elif name=='query_learned_material':
                data=self.service.core.call('query_records',args)
            else:
                data=public_progress(self.service.core.call('manage',args))
            return {'status':'ok','data':data}
        except CoreError as exc:
            status = 'failed' if exc.code in ('BAD_REQUEST', 'SERVICE_REJECTED') else 'unknown'
            return {'status':status, 'data':None, 'error':exc.code}
        except LearningError:
            return {'status':'failed','data':None,'error':'学习请求未通过授权、范围或参数校验。'}
        except Exception:
            return {'status':'unknown','data':None,'error':'学习服务暂不可用；结果未确认。'}

    async def handle(self, request):
        ident=request.get('id')
        method=request.get('method')
        if method=='notifications/initialized': return None
        if method=='initialize':
            result={'protocolVersion':'2024-11-05','capabilities':{'tools':{}},'serverInfo':{'name':'secretary-school','version':'0.1.0'}}
        elif method=='tools/list':
            result={'tools':[{'name':name,'description':name.replace('_',' '),'inputSchema':s} for name,s in TOOLS.items()]}
        elif method=='tools/call':
            params=request.get('params',{})
            data=await self.call_tool(params.get('name'),params.get('arguments',{}))
            result={'content':[{'type':'text','text':json.dumps(data,ensure_ascii=False)}], 'isError':data['status']=='failed'}
        else: return {'jsonrpc':'2.0','id':ident,'error':{'code':-32601,'message':'Method not found'}}
        return {'jsonrpc':'2.0','id':ident,'result':result}


async def serve(bridge, incoming, outgoing):
    """Host integration supplies the bridge; line-delimited MCP stdio transport."""
    for line in incoming:
        try: response=await bridge.handle(json.loads(line))
        except (ValueError,TypeError,AttributeError): response={'jsonrpc':'2.0','id':None,'error':{'code':-32700,'message':'Invalid request'}}
        if response is not None:
            outgoing.write(json.dumps(response,ensure_ascii=False)+'\n');outgoing.flush()


def build_bridge(socket_path, *, runner=None, enrollment_key=None):
    """Host composition seam; no ambient owner, grant, provider or host socket."""
    return Bridge(SchoolService(LearningCorePort(socket_path), runner), enrollment_key)


def main():
    socket_path = os.environ.get('ASSISTHUB_CORE_SOCKET')
    if not socket_path:
        sys.stderr.write('secretary-school: ASSISTHUB_CORE_SOCKET is required.\n')
        return 78
    asyncio.run(serve(build_bridge(socket_path), sys.stdin, sys.stdout))
    return 0


if __name__=='__main__': raise SystemExit(main())
