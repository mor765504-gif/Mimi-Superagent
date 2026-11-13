"""mount-v1 JSON endpoints; app.services contains trusted real host instances."""
from server.shared.materials import call_materials, MaterialAdapterError

PREFIX = '/api/features/attachments'


def register(app):
    def handler(operation, *, query=False, links=False):
        def handle(request):
            try:
                if query:
                    if any(len(values)!=1 for values in request.query.values()):
                        raise MaterialAdapterError(400,'ambiguous_material_query')
                    payload = {key:values[0] for key,values in request.query.items()}
                else:
                    payload = request.json
                if not isinstance(payload,dict):
                    raise MaterialAdapterError(400,'object_required')
                return call_materials(app,request,operation,payload,links=links)
            except MaterialAdapterError as exc:
                return exc.status, {'error':{'code':exc.code,'message':str(exc)}}
            except Exception as exc:
                # Host domain errors have explicit status/code. Unexpected host
                # faults are unavailable, never expose private paths or exception text.
                status = getattr(exc,'status',503)
                code = getattr(exc,'code','materials_host_unavailable')
                return status, {'error':{'code':code,'message':code}}
        return handle
    for operation in ('policy','lookup','original','history'):
        app.route('GET',PREFIX+'/'+operation)(handler(operation,query=True))
    for operation in ('upload','cancel','bind'):
        app.route('POST',PREFIX+'/'+operation)(handler(operation))
    for operation in ('create','apply','dismiss','lookup'):
        app.route('POST',PREFIX+'/links/'+operation)(handler(operation,links=True))
