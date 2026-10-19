"""Request-local Hermes ingress. No tools, no second gateway, no cached identity."""
import json
import os
import re

# P7 extraction reuses import_travel_offer's acquired material and trusted ingress.
# Discovery is opt-in and requires trusted current-turn ingress.
TOOLS=('compare_flights','verify_flight_offer','import_travel_offer','manage_flight_watch','get_flight_comparison')

def session_value(name):
    from gateway.session_context import get_session_env
    return get_session_env(name)

def client():
    from assisthub_core.core_protocol import CoreClient
    return CoreClient(os.environ['ASSISTHUB_CORE_SOCKET'])

def identity():
    if session_value('HERMES_SESSION_PROFILE')!='frugal':return None
    platform=session_value('HERMES_SESSION_PLATFORM')
    if platform=='api_server':
        from adapters.mimi_desk.api_ingress import current_identity
        return current_identity()
    if platform not in ('feishu','lark','wecom'):raise ValueError('frugal_requires_gateway')
    a={'sender_id':session_value('HERMES_SESSION_USER_ID'),'chat_id':session_value('HERMES_SESSION_CHAT_ID'),'message_id':session_value('HERMES_SESSION_MESSAGE_ID')}
    if not all(a.values()):raise ValueError('trusted_gateway_context_missing')
    if platform=='wecom':
        # Current task only: ambient session variables cannot mint an ingress.
        from gateway import session_context
        from agent.secret_scope import get_secret
        if not session_context.session_context_engaged():raise ValueError('actual_session_required')
        for name in ('PLATFORM','PROFILE','USER_ID','CHAT_ID','MESSAGE_ID','CHAT_TYPE'):
            value=session_context._VAR_MAP['HERMES_SESSION_'+name].get()
            if value is session_context._UNSET or not value:raise ValueError('task_session_required')
        owner=get_secret('ASSISTHUB_WECOM_OWNER_USERID')
        if not owner or a['sender_id']!=owner or session_value('HERMES_SESSION_CHAT_TYPE')!='dm':
            raise ValueError('wecom_owner_dm_required')
        return a
    # The same verified Feishu sender can arrive as user_id in text and open_id
    # in a card callback. Only the operator-bound, profile-scoped pair may alias.
    from agent.secret_scope import current_secret_scope
    binding=current_secret_scope() or {}
    alias=binding.get('FRUGAL_GATEWAY_USER_ID','')
    owner=binding.get('FRUGAL_OWNER_ID','')
    chat=binding.get('FRUGAL_CHAT_ID','')
    if alias and owner.startswith('ou_') and a['sender_id']==alias and a['chat_id']==chat:
        a['sender_id']=owner
    return a

def pre_llm_call(user_message=None,**kwargs):
    try:
        who=identity()
        if who is None:return None
        text=user_message if isinstance(user_message,str) else ''
        material=client().travel('register_material',dict(who,kind='text',content=text))
        turn=client().travel('register_turn',dict(who,material_ref=material['material_ref']))
        if turn.get('blocked'):return {'context':'frugal卡片身份/版本校验失败，不执行按钮动作。'}
        action=turn.get('action')
        if action:
            if action['action']=='watch_prompt':return {'context':'用户点了盯价条件入口。先询问阈值、截止时间与检查周期；尚未创建盯价。'}
            return {'context':'此按钮已由Core核对身份/版本/有效期。只执行以下工具及参数：'+json.dumps(action,ensure_ascii=False)}
        return None
    except Exception:
        return {'context':'frugal入口不可用；未登记可信当前消息，不执行写入。'}

def pre_tool_call(tool_name='',args=None,**kwargs):
    if session_value('HERMES_SESSION_PROFILE')!='frugal':return None
    discovery=tool_name=='find_travel_promotions' or tool_name.endswith('_find_travel_promotions')
    if discovery and os.environ.get('FRUGAL_PROMOTION_FIND_ENABLED')!='true':
        return {'action':'block','message':'公开活动发现尚不可用；宿主来源桥接未接通。'}
    name=next((n for n in TOOLS + (('find_travel_promotions',) if discovery else ()) if tool_name==n or tool_name.endswith('_'+n)),None)
    if name is None:return None
    try:
        who=identity();arguments=dict(args or {});arguments.pop('request_key',None);turn=client().travel('read_turn',who)
        if not turn or turn.get('message_id')!=who['message_id']:raise ValueError('current_turn_unregistered')
        if turn.get('blocked'):raise ValueError('invalid_card_context')
        if turn and turn.get('message_id')==who['message_id'] and turn.get('action'):
            action=turn['action']
            if action['action']!='watch_prompt':
                if name!=action['tool'] or arguments!=action['arguments']:raise ValueError('card_action_mismatch')
        if name=='import_travel_offer':
            if not turn.get('material_ref'):raise ValueError('material_unavailable')
            source=client().travel('resolve_material',{'material_ref':turn['material_ref']})
            kind=arguments['material_type'];content=source['content']
            if kind=='url':
                urls=re.findall(r'https://[^\s<>]+',content)
                if len(urls)!=1:raise ValueError('one_material_url_required')
                content=urls[0]
            material=client().travel('register_material',dict(who,kind=kind,content=content))
            arguments['material_ref']=material['material_ref']
        if name=='get_flight_comparison' or name=='manage_flight_watch' and arguments.get('operation')=='list':return None
        if name=='find_travel_promotions':
            from adapters.flight_compare.mcp_server import validate_arguments, FIND_PROMOTIONS_SPEC
            validate_arguments(name,dict(arguments,request_key='gateway'),[FIND_PROMOTIONS_SPEC])
            snapshot=client().travel('read_comparison',{'comparison_id':arguments['comparison_id']})
            arguments['expected_revision']=snapshot['revision']
        receipt=client().travel('register_ingress',dict(who,tool=name,arguments=arguments))
        if receipt.get('error'):
            if name=='compare_flights' and receipt['error'].get('code')=='message_operation_payload_conflict':
                return {'action':'block','message':'本条消息已按原条件发起过一次比价，不会用改动后的条件再查；如需改条件，请让用户发一条新消息。可用 get_flight_comparison 读取已有结果。'}
            raise ValueError('ingress_rejected')
        key=receipt['request_key']
        if name=='find_travel_promotions':
            from adapters.flight_compare.intelligence import ingress_key
            key=ingress_key(key,arguments.pop('expected_revision'))
        return {'action':'modify','args':dict(arguments,request_key=key)}
    except Exception:return {'action':'block','message':'可信frugal入口验证失败；未执行写入。请在专门窗口重新发起。'}

def pre_gateway_dispatch(event=None, **kwargs):
    # Hermes 0.21.4 synthetic card events carry the verified event id on the
    # envelope, while command session binding reads source.message_id.
    source = getattr(event, 'source', None)
    platform = getattr(getattr(source, 'platform', None), 'value', None)
    if (getattr(source, 'profile', None) == 'frugal' and platform in ('feishu', 'lark', 'wecom')
            and not getattr(event, 'internal', False)
            and str(getattr(event, 'text', '')).startswith('/card button ')
            and isinstance(getattr(event, 'message_id', None), str) and event.message_id):
        try:
            from agent.secret_scope import current_secret_scope
            binding = current_secret_scope() or {}
            sender = getattr(source, 'user_id', None)
            if platform=='wecom':
                from agent.secret_scope import get_secret
                owner=get_secret('ASSISTHUB_WECOM_OWNER_USERID')
                if not owner or sender!=owner or getattr(source,'chat_type',None)!='dm' or not source.chat_id:
                    return None
            else:
                owner = binding.get('FRUGAL_OWNER_ID', '')
                chat = binding.get('FRUGAL_CHAT_ID', '')
                alias = binding.get('FRUGAL_GATEWAY_USER_ID', '')
                if not owner or not chat or getattr(source, 'chat_id', None) != chat:
                    return None
                if sender != owner and not (alias and owner.startswith('ou_') and sender == alias):
                    return None
        except Exception:
            return None
        if not getattr(source, 'message_id', None):
            source.message_id = event.message_id
        if platform in ('feishu','lark') and not event.message_id.startswith('om_'):
            # Hermes replies from event.message_id, independently of source.
            # Empty override means a new chat message in Feishu; preserve the
            # synthetic event/source id for Core turn identity and deduplication.
            event.reply_anchor_override = ''
    # No authorization here: native gateway admission and Core identity checks
    # still run; never derive an identity or message id from button JSON.
    return None

def card_command(raw_args, ctx):
    try:
        who = identity()
        if who is None or not raw_args.startswith('button '):
            raise ValueError('invalid_card_context')
        pre_llm_call(user_message='/card ' + raw_args)
        turn = client().travel('read_turn', who)
        if not turn or turn.get('blocked') or not turn.get('action'):
            raise ValueError('invalid_card_context')
        material = client().travel('resolve_material', {'material_ref':turn['material_ref']})
        if material['content'] != '/card ' + raw_args:
            raise ValueError('card_turn_payload_mismatch')
        action = turn['action']
        if action['action'] == 'watch_prompt':
            return '请补充盯价阈值、截止时间与检查周期；尚未创建盯价。'
        gate = pre_tool_call(tool_name=action['tool'], args=action['arguments'])
        if gate is None and action['tool'] == 'get_flight_comparison':
            arguments = action['arguments']  # Core-resolved read action; no write credential
        elif gate and gate.get('action') == 'modify':
            arguments = gate['args']
        else:
            raise ValueError('invalid_card_context')
        from tools.mcp_tool_schema import mcp_prefixed_tool_name
        return ctx.dispatch_tool(mcp_prefixed_tool_name('flight-compare', action['tool']), arguments)
    except Exception:
        return 'frugal卡片身份/版本校验或执行失败；未确认操作成功。'

def register(ctx):
    ctx.register_hook('pre_llm_call',pre_llm_call)
    ctx.register_hook('pre_tool_call',pre_tool_call)
    ctx.register_hook('pre_gateway_dispatch',pre_gateway_dispatch)
    ctx.register_command('card', lambda raw_args: card_command(raw_args, ctx),
                         description='执行已绑定的 frugal 卡片动作', args_hint='button <payload>')
