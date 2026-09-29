"""Core receipts fence Lark delivery. Unknown never enters an automatic retry."""
from adapters.lark_status.lark import LarkUnknown,LarkRejected
from .card import render_comparison

def deliver(client,lark,snapshot,candidate=None):
    claim_args=candidate or {'comparison_id':snapshot['comparison_id'],'revision':snapshot['revision'],'event_key':f"comparison:{snapshot['comparison_id']}:{snapshot['revision']}"}
    claim=client.travel('claim_delivery',claim_args)
    if not claim['claimed']:return claim
    did=claim['delivery_id'];send_started=False
    try:
        actions=client.travel('create_actions',{'comparison_id':snapshot['comparison_id'],'revision':snapshot['revision']})
        card=render_comparison(snapshot,actions,notification=claim.get('notification'))
        client.travel('check_delivery',{'delivery_id':did})
        mid=claim.get('previous_message_id')
        send_started=True
        if mid:lark.update_card(mid,card)
        else:mid=lark.send_card(claim['target_chat'],card,did)
        return client.travel('record_delivery',{'delivery_id':did,'status':'sent','message_id':mid})
    except LarkRejected:return client.travel('record_delivery',{'delivery_id':did,'status':'failed'})
    except LarkUnknown:return client.travel('record_delivery',{'delivery_id':did,'status':'unknown'})
    except Exception:
        # Rendering/fencing failures before any send are definite failures.
        status='unknown' if send_started else 'failed'
        try:return client.travel('record_delivery',{'delivery_id':did,'status':status})
        except Exception:return {'status':'unknown','delivery_id':did}
