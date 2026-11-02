"""School admin facade delegating finite conn operations to released Core.

The trusted caller supplies owner/scope and request keys and owns the existing
outer transaction. Core resolves current source evidence and object authority;
CommandAbort propagates unchanged so the caller can roll back every effect.
"""
from assisthub_core import admin_cases as core_admin, contracts as c


def create_admin_case(conn,args,now,*,owner_ref,scope):
    return core_admin.create_admin_case(conn,args,now,owner_ref=owner_ref,scope=scope)


def set_admin_phase(conn,args,now,*,owner_ref,scope):
    return core_admin.set_admin_phase(conn,args,now,owner_ref=owner_ref,scope=scope)


def request_admin_supplement(conn,args,now,*,owner_ref,scope):
    return core_admin.request_admin_supplement(conn,args,now,owner_ref=owner_ref,scope=scope)


def decide_admin_case(conn,args,now,*,owner_ref,scope):
    return core_admin.decide_admin_case(conn,args,now,owner_ref=owner_ref,scope=scope)


def close_admin_case(conn,args,now,*,owner_ref,scope):
    return core_admin.close_admin_case(conn,args,now,owner_ref=owner_ref,scope=scope)


def read_admin_case(conn,case_id,*,owner_ref,scope):
    return core_admin.read_admin_case(conn,case_id,owner_ref=owner_ref,scope=scope)


class AdminCaseConsumer:
    """Actual callable consumer of an I0-configured host port, not a transport.

    The port must authenticate host owner/scope and generate the request_key
    outside model args, executing each finite operation in ONE Store transaction.
    Absence of this port is explicit unconfigured, never simulated success.
    """
    OPERATIONS=frozenset({'create_admin_case','set_admin_phase','request_admin_supplement',
                          'decide_admin_case','close_admin_case'})

    def __init__(self,host_port=None): self.port=host_port

    def call(self,operation,args):
        if operation not in self.OPERATIONS or not isinstance(args,dict): raise ValueError('admin_operation_invalid')
        c._json_structure(args,reject_authority=True)
        if self.port is None: return {'applied':False,'reason':'student_admin_unconfigured'}
        return self.port.command(operation,args)

    def read(self,case_id):
        c._nonblank(case_id,'case_id')
        if self.port is None: return {'status':'unavailable','reason':'student_admin_unconfigured'}
        return self.port.read_admin_case(case_id)

    def create_from_turn(self,kind,subject,credential):
        """Existing signed host entry only. Core derives its durable key.

        No source/phase is synthesized; source preparation stays with the host.
        """
        c._nonblank(kind,'kind',500); c._nonblank(subject,'subject',500)
        if self.port is None: return {'applied':False,'reason':'student_admin_unconfigured'}
        return self.port.command('create_admin_case',{'kind':kind,'subject':subject,'credential':credential})
