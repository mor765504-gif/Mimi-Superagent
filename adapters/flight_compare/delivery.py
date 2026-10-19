"""Core receipts fence Lark delivery. Unknown never enters an automatic retry."""
from adapters.lark_status.lark import LarkUnknown,LarkRejected
from .card import render_comparison, render_wecom_decision
from adapters.notify.factory import as_notifier, is_wecom

def deliver(client,lark,snapshot,candidate=None):
    lark=as_notifier(lark)
    claim_args=candidate or {'comparison_id':snapshot['comparison_id'],'revision':snapshot['revision'],'event_key':f"comparison:{snapshot['comparison_id']}:{snapshot['revision']}"}
    claim=client.travel('claim_delivery',claim_args)
    if not claim['claimed']:return claim
    did=claim['delivery_id'];send_started=False
    try:
        actions=client.travel('create_actions',{'comparison_id':snapshot['comparison_id'],'revision':snapshot['revision']})
        card=render_comparison(snapshot,actions,notification=claim.get('notification'))
        needs_decision = bool(snapshot.get('requires_decision') or
            (claim.get('notification') or {}).get('notification_kind') == 'conditional_opportunity')
        decision=None
        if is_wecom(lark) and needs_decision:
            decision=render_wecom_decision(snapshot,actions,claim.get('notification'))
        client.travel('check_delivery',{'delivery_id':did})
        mid=claim.get('previous_message_id')
        if is_wecom(lark):
            if needs_decision:
                after=None
                if isinstance(decision,tuple):
                    companion, decision=decision
                    if companion:
                        send_started=True
                        after=lark.send_markdown(companion,dedupe_key=did+':details')
                send_started=True
                mid=lark.send_card(decision,dedupe_key=did,after=after)
            else:
                text='\n'.join(e.get('content','') for e in card.get('elements',[]) if e.get('tag')=='markdown')
                send_started=True
                mid=lark.send_markdown(text[:4000],dedupe_key=did)
            # Core has no queued delivery state. Preserve the fence as unknown
            # until the outbox receipt is reconciled, never claim remote sent.
            return client.travel('record_delivery',{'delivery_id':did,'status':'unknown','message_id':mid})
        send_started=True
        if mid:lark.update_card(mid,card)
        else:mid=lark.send_card(card,to='chat:'+claim['target_chat'],dedupe_key=did)
        return client.travel('record_delivery',{'delivery_id':did,'status':'sent','message_id':mid})
    except LarkRejected:return client.travel('record_delivery',{'delivery_id':did,'status':'failed'})
    except LarkUnknown:return client.travel('record_delivery',{'delivery_id':did,'status':'unknown'})
    except Exception:
        # Rendering/fencing failures before any send are definite failures.
        status='unknown' if send_started else 'failed'
        try:return client.travel('record_delivery',{'delivery_id':did,'status':status})
        except Exception:return {'status':'unknown','delivery_id':did}


def reconcile_outbox(client, notifier):
    """Advance Core's unknown fence only from a bound gateway acknowledgement.

    Core checks delivery/chat/message binding. Failed/uncertain sends retain
    their fence and need review; no negative receipt is treated as proof that
    there was no remote effect. Repeated positive receipts are idempotent.
    """
    import logging
    from adapters.notify.receipts import iter_receipts, read_receipt
    if not is_wecom(notifier):return
    skipped=0
    for receipt in iter_receipts(notifier.spool_dir,source=notifier.source):
        if receipt.get('to')!='owner' or not receipt.get('dedupe_key'):continue
        ack=receipt
        if receipt['status']=='deduplicated':
            try:
                ack=read_receipt(receipt.get('duplicate_of'),notifier.spool_dir)
            except (ValueError,OSError):
                skipped+=1
                logging.getLogger(__name__).warning('receipt_skipped file=%s count=%d',receipt['id']+'.receipt.json',skipped)
                continue
            if (not ack or ack.get('to')!=receipt['to'] or
                    ack.get('dedupe_key')!=receipt['dedupe_key'] or ack.get('source')!=receipt.get('source')):continue
        if ack['status']!='sent' or not ack.get('chat_id'):continue
        did=receipt['dedupe_key'];mid=receipt['id']
        evidence=dict(delivery_id=did,chat_id=ack['chat_id'],message_id=mid,
                      evidence_ref='wecom:outbox:'+ack['id'])
        try:
            # A crash may have left Core pending after local enqueue. Move to
            # unknown first so Core enforces its reconciliation chat binding.
            client.travel('record_delivery',dict(delivery_id=did,status='unknown',message_id=mid))
            client.travel('record_delivery',dict(delivery_id=did,status='sent',message_id=mid,reconciliation=evidence))
        except Exception:
            # Missing/mismatched/stale Core identity stays fenced. No resend.
            continue
