"""Persist before sending; only an explicit readback can resolve uncertainty."""


class Delivery:
    def __init__(self, core, documents):
        self.core, self.documents = core, documents

    def deliver(self, artifact_id, request_key, target='current_chat'):
        receipt=self.core.call('claim_delivery',{'artifact_id':artifact_id,'request_key':request_key,'target':target})
        if not receipt['claimed']:
            return receipt
        did=receipt['delivery_id']
        try:
            content=self.core.artifact_content(artifact_id)
            artifact=self.core.call('read_artifact',{'artifact_id':artifact_id})
            self.core.call('check_delivery',{'delivery_id':did})
            file_id=self.documents.upload_document(content,artifact['media_type'],did)
            # Cancellation during upload must prevent the send.
            target_info=self.core.call('check_delivery',{'delivery_id':did})
            outcome=self.documents.send_document(file_id,target_info['target_chat'],did)
            return self._record(did,outcome)
        except Exception:
            # Includes persistence failure after an external effect: a durable unknown
            # claim blocks retries with both the same and newly supplied request keys.
            return self.core.call('read_delivery',{'delivery_id':did})

    def _record(self, did, outcome):
        status=outcome.get('status','unknown')
        args={'delivery_id':did,'status':status if status in ('sent','failed') else 'unknown',
              'message_id':outcome.get('message_id'),'evidence':outcome.get('evidence')}
        return self.core.call('record_delivery',args)

    def reconcile(self, delivery_id):
        receipt=self.core.call('read_delivery',{'delivery_id':delivery_id})
        if receipt['status']!='unknown':
            return receipt
        # Readback is permitted after cancellation; this grants no send permission.
        target=self.core.call('delivery_readback_target',{'delivery_id':delivery_id})
        outcome=self.documents.readback(delivery_id,target['target_chat'])
        return self._record(delivery_id,outcome)
