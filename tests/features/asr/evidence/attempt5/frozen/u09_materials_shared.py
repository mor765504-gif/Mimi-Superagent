"""U09 host adapter. This layer owns no database, policy or identity inference."""


class MaterialAdapterError(Exception):
    def __init__(self, status, code):
        self.status, self.code = status, code
        super().__init__(code)


def call_materials(app, request, operation, payload, *, links=False):
    auth = request.auth
    if not isinstance(auth,dict) or auth.get('authenticated') is not True or not auth.get('principal'):
        raise MaterialAdapterError(401,'authenticated_host_identity_required')
    if payload.get('session_id') not in auth.get('allowed_sessions',[]):
        raise MaterialAdapterError(403,'session_forbidden')
    services = app.services
    service = services.get('attachment_links' if links else 'attachments')
    if service is None:
        raise MaterialAdapterError(503,'link_ingress_unconfigured' if links else 'materials_host_unconfigured')
    # Exceptions propagate to the route's truthful response; no sample fallback.
    return service.call(operation,payload,auth)
