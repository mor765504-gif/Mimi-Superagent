"""Explicit gateway setup for legacy domain fixtures; never patch Core authority."""

TOOLS = {'start_comparison':'compare_flights', 'manage_watch':'manage_flight_watch',
         'prepare_verify':'verify_flight_offer', 'import_promotion':'import_travel_offer'}


def register_turn(call, who, content='fixture request'):
    material = call('register_material', dict(who, kind='text', content=content))
    return call('register_turn', dict(who, **material))


def ingress(call, args):
    content = 'fixture request'
    if args['tool'] == 'import_travel_offer':
        content = call('resolve_material', {'material_ref':args['arguments']['material_ref']})['content']
    register_turn(call, {k:args[k] for k in ('sender_id','chat_id','message_id')}, content)
    return call('register_ingress', args)


def authorized_args(call, operation, args, owner='owner', chat='chat'):
    """Authorize fixtures using the same material/turn/ingress sequence as gateway."""
    if operation == 'manage_watch' and args.get('operation') == 'list':
        return args
    args = dict(args)
    tool = TOOLS[operation]
    public = {k:v for k,v in args.items() if k not in ('request_key','candidate')}
    who = dict(sender_id=owner, chat_id=chat, message_id='fixture:'+args.get('request_key','missing'))
    if operation == 'import_promotion':
        material = call('resolve_material', {'material_ref':args['material_ref']})
        register_turn(call, who, material['content'])
        bound = call('register_material', dict(who, kind=material['kind'], content=material['content']))
        # Keep rules tied to the acquired material registered for this event.
        if 'candidate' in args:
            import copy
            args['candidate'] = copy.deepcopy(args['candidate'])
            for rule in args['candidate'].get('extracted_rules', []):
                if rule.get('evidence_ref') == args['material_ref']:
                    rule['evidence_ref'] = bound['material_ref']
        public.update(bound, material_type=material['kind'])
        args.update(public)
    else:
        register_turn(call, who)
    receipt = call('register_ingress', dict(who, tool=tool, arguments=public))
    if receipt.get('error'):
        raise AssertionError(receipt)
    args.update(receipt)
    return args


def travel_write(call, operation, args, owner='owner', chat='chat'):
    return call(operation, authorized_args(call, operation, args, owner, chat))
