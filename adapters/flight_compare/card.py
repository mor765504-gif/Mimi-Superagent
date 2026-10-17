"""Pure Lark rendering; displayed timestamp is the observation, never render time."""
from decimal import Decimal
from urllib.parse import urlsplit
from assisthub_core.travel.ranking import rank_offers
from assisthub_core.travel.contracts import instant,CURRENCY_DIGITS

def money(value,currency):
    return '待确认' if value is None else f'{currency} {Decimal(value)/(10**CURRENCY_DIGITS[currency]):f}'
def safe_link(url):
    try:p=urlsplit(url or '');return url if p.scheme=='https' and p.hostname in ('www.google.com','m.ly.com','www.trip.com','www.agoda.com') and not p.username and not p.password and p.port in (None,443) else None
    except ValueError:return None

def assumption_text(assumptions):
    labels={'eligibility_unknown':'你符合活动资格','eligibility_unverified':'你符合活动资格',
        'quota_unknown':'名额仍可用','claim_required':'已完成领取或报名','uses_unknown':'至少还有一次可用次数',
        'membership_unverified':'会员资格已满足','student_status_unverified':'学生资格已满足','new_user_unverified':'新客条件已满足',
        'payment_method_unverified':'付款方式符合要求','app_confirmation_required':'App 内资格与金额得到确认',
        'channel_confirmation_required':'活动所需渠道可用','same_price_on_required_channel':'该渠道仍提供相同票品与基础价格',
        'stack_relation_unknown':'不与其他优惠叠加使用','standalone_no_other_promotions':'仅单独使用该优惠',
        'market_unverified':'销售市场符合要求'}
    return '；'.join(dict.fromkeys(labels.get(a['condition'],'活动条件仍需核实')+('（'+a['required_channel']+'）' if a.get('required_channel') else '') for a in assumptions))

def render_comparison(snapshot,actions=None,notification=None):
    actions=actions or {};q=snapshot['parsed_query'];coverage=snapshot['coverage'];elements=[]
    def md(text):elements.append({'tag':'markdown','content':text})
    md(f"{' / '.join(q['origin_airports'])} → {' / '.join(q['destination_airports'])} · {', '.join(q['outbound_dates'])}\n返程：{', '.join(q.get('return_dates',[])) or '单程'} · {q.get('adults',1)} 成人 / {len(q.get('children_ages',[]))} 儿童 / {q.get('infants',0)} 婴儿 · {q.get('cabin','economy')}\n行李要求：{q.get('baggage_required',{})}\n状态 {snapshot['status']} · revision {snapshot['revision']} · 更新 {snapshot['updated_at']}")
    md('本次覆盖：计划 {planned} · 返回 {success} · 明确无票 {no_inventory} · 失败 {failed} · 未查 {budget_exhausted}'.format(**coverage))
    ranked=snapshot.get('ranked') or rank_offers(snapshot.get('offers',[]),q,{'now':instant(snapshot['updated_at']),'promotions':snapshot.get('promotions',[])})
    eligible=ranked['eligible'];conditional=ranked['conditional'];display=(eligible+conditional)[:3]
    if notification and notification.get('notification_kind')=='conditional_opportunity':
        md(f"**待确认机会 · 待确认条件估算 {money(notification['price'],notification['currency'])}**\n报价 {notification['offer']['offer_id']}。需先确认以下假设，不能据此认定可按此价购买：\n{assumption_text(notification['assumptions'])}")
    md('本次已查渠道中的候选；金额待确认的报价不参加完整付款价排名。')
    for o in display:
        currency=o['currency'];pricing=o.get('pricing',{});route='\n'.join(f"{s['origin']} {s['departure_at']} → {s['destination']} {s['arrival_at']} {s.get('marketing_flight_id') or s.get('operating_flight_id','')}" for s in o['segments'])
        evidence='结算页观测（不锁价）' if o['observation_stage']=='checkout' else '尚未核实到结算页'
        md(f"{route}\n销售商：{o['seller']} · 销售市场：{o.get('market') if o.get('market') not in (None,'unknown','') else '待确认'} · 渠道：{o.get('channel') if o.get('channel') not in (None,'unknown','') else '待确认'}\n行李：{o.get('baggage') or '待确认'} · 退改：{o.get('fare_rules') or '待确认'}\n展示价 {money(o.get('display_price'),currency)} · 含税报价 {money(o.get('quoted_total'),currency)}\n即时优惠 {money(pricing.get('instant_discount_total'),currency)} · 当前预计付款 **{money(o.get('cash_due_now_estimate'),currency)}**\n事后收益 {money(pricing.get('post_purchase_benefit_estimate'),currency)} · 新增成本 {money(pricing.get('incremental_eligibility_cost'),currency)} · 有效成本 {money(o.get('effective_cost_estimate'),currency)}\n{evidence} · {o['observed_at']} · {o.get('freshness',{}).get('status','unknown')}\n待确认：{', '.join(o.get('missing_constraints',[])) or o.get('required_user_action') or '请在付款前重新核价'}")
        for scenario in pricing.get('conditional_scenarios',[])[:3]:
            md(f"待确认条件估算：{money(scenario['cash_due_now_estimate'],currency)} · 假设：{assumption_text(scenario['assumptions'])}\n该金额不计入已确认价格；需核实条件后重新核价。")
        buttons=[]
        for a in actions.get(o['offer_id'],[]):
            label={'verify':'核一下这张','promotions':'看优惠条件','watch_prompt':'低于这个价提醒我'}[a['action']]
            buttons.append({'tag':'button','text':{'tag':'plain_text','content':label},'value':{'frugal_action_ref':a['action_ref']}})
        link=safe_link(o.get('booking_url')) if o.get('booking_link_verified') and not (notification and notification.get('notification_kind')=='conditional_opportunity') else None
        if link:buttons.append({'tag':'button','text':{'tag':'plain_text','content':'去平台购买'},'url':link})
        else:
            fallback=safe_link(o.get('source_url'))
            if fallback:buttons.append({'tag':'button','text':{'tag':'plain_text','content':'打开搜索页'},'url':fallback})
            md('卖方购买链接尚未验证；可复制上方完整条件到平台核对。')
        if buttons:elements.append({'tag':'action','actions':buttons})
    if not display:md('本次没有可推荐的完整报价。以下列出覆盖与失败原因。')
    md('\n'.join(f"{s['provider_id']}：{s['status']} · {s.get('reason') or ''} · {s.get('searched_at') or '尚未查询'}" for s in coverage['sources']))
    promotion_coverage=snapshot.get('promotion_coverage',{})
    if promotion_coverage:md(f"公开活动来源：{promotion_coverage.get('status')} · {promotion_coverage.get('observed_at') or '未取得新观测'}")
    for promotion in snapshot.get('promotions',[]):
        md(f"活动 {promotion.get('campaign_id',promotion['rule_id'])}：{promotion.get('eligibility_status','unknown')}。{promotion.get('evidence_excerpt','')}\n待确认：{', '.join(promotion.get('unresolved_conditions',[]))}")
    remaining=len(snapshot.get('offers',[]))-len(display)
    if remaining>0:md(f'另外保留 {remaining} 个报价；询问“全部结果”查看。')
    if q.get('unsearched_combinations'):md(f"日期/机场预算外组合 {len(q['unsearched_combinations'])} 组，未查询。")
    return {'config':{'wide_screen_mode':True},'header':{'title':{'tag':'plain_text','content':'勤俭持家的秘秘 · '+('待确认机会' if notification and notification.get('notification_kind')=='conditional_opportunity' else '机票比价')},'template':'blue'},'elements':elements}


def render_wecom_decision(snapshot, actions, notification=None, *, builder=None):
    """B3 integration port: builder(snapshot, actions, notification) -> template_card.

    CONTRACT r1 freezes module/key encoding but not a builder function name.
    The controller wires the reviewed B3 pure function here after integration.
    Until then no synthetic actionable button is advertised.
    """
    if builder is not None:
        return builder(snapshot, actions, notification)
    return {'card_type':'text_notice',
            'main_title':{'title':'机票比价 · 待确认', 'desc':'请在私聊中确认条件后继续'},
            'sub_title_text':'本次候选需要你拍板。交互按钮待接线；请在私聊中询问机票比价结果。'}
