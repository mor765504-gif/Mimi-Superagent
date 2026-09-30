"""Compose existing P3 reads and optional host search without P2 changes."""
import copy
from adapters.intelligence import ReadTool, ReadToolRegistry
from adapters.public_research.intelligence import public_tools
from adapters.public_research.evidence import public_url
from adapters.public_research.web import WebAdapter


class CombinedRegistry:
    def __init__(self,base,search):self.base,self.search=base,search
    def definitions(self,context):return self.base.definitions(context)+self.search.definitions(context)
    def prepare(self,name,arguments,context):
        return (self.search if name=='search_web' else self.base).prepare(name,arguments,context)
    async def invoke(self,tool,args,context):
        return await self.base.invoke(tool,args,context)


def combined_tools(*,github,public_text,web_search=None):
    base=public_tools(github=github,public_text=public_text)
    if web_search is None:return base
    def build(collected,gaps,domains):
        async def search(args,context):
            if context.cancel_token.is_set():raise ValueError('cancelled')
            result=await web_search.search_public(args['query'],allowed_domains=tuple(domains))
            if not isinstance(result,dict) or result.get('status') not in ('ok','partial','unknown'):raise ValueError('search_shape')
            refs=result.get('sources',[])
            if not isinstance(refs,list) or len(refs)>100:raise ValueError('search_sources_limit')
            # No model-authored source becomes trusted evidence. This is a host
            # injected read port; it must provide its own observed source links.
            for raw in refs:
                if not isinstance(raw,dict) or not isinstance(raw.get('source_id'),str) or not public_url(raw.get('url'),domains):raise ValueError('search_evidence_policy')
                if not any(s['source_id']==raw['source_id'] for s in collected):collected.append(copy.deepcopy(raw))
            coverage=result.get('coverage_gaps',[])
            if not isinstance(coverage,list) or any(not isinstance(x,str) for x in coverage):raise ValueError('search_coverage_shape')
            gaps.extend(coverage)
            return result
        extra=ReadToolRegistry([ReadTool('search_web','Search public pages using the host-installed read port.',
            {'type':'object','properties':{'query':{'type':'string'}},'required':['query'],'additionalProperties':False},search)])
        return CombinedRegistry(base(collected,gaps,domains),extra)
    return build


class HostWeb(WebAdapter):
    def __init__(self,*args,search_available=False,**kwargs):
        super().__init__(*args,**kwargs); self.search_available=search_available
    async def research(self,execution_id,arguments):
        result=await super().research(execution_id,arguments)
        if self.search_available:
            result['capabilities']['web_search']={'availability':'available','reason':'host_public_search_injected'}
        return result
