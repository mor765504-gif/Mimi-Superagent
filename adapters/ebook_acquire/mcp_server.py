"""In-process named tool dispatcher. No live MCP/ingress registration in P4.

The host supplies trusted request keys; they are absent from model tool schemas.
Only the public projection crosses this boundary. Internal handles are tool state,
not instructions asking the user to supply owner IDs or filesystem paths.
"""
TOOLS = {
    'find_ebooks': ('query',),
    'get_ebook_request': ('request_id','view'),
    'acquire_ebook': ('request_id','candidate_id','expected_candidate_version'),
    'deliver_ebook': ('artifact_id','target'),
}
PRIVATE_FIELDS = frozenset(('request_key','owner','profile','target_chat','sha256','source_record_id','filename','download_url','source_refs','query'))


def public_result(value):
    if isinstance(value,dict):
        return {k:public_result(v) for k,v in value.items() if k not in PRIVATE_FIELDS}
    if isinstance(value,list):
        return [public_result(v) for v in value]
    return value


def dispatch(service, name, arguments, *, trusted_request_key):
    if name not in TOOLS or not isinstance(arguments,dict) or set(arguments)-set(TOOLS[name]):
        raise ValueError('invalid_tool_arguments')
    args=dict(arguments)
    if name!='get_ebook_request':
        args['request_key']=trusted_request_key
    return public_result(getattr(service,name)(**args))
