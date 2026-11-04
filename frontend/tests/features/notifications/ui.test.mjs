import test from 'node:test';
import assert from 'node:assert/strict';
import feature, {statusText, centerHTML} from '../../../web/features/notifications/feature.js';

test('queued, sent, unknown and failure remain distinct; only ACK grants delivery label',()=>{
  assert.equal(feature.id,'notifications');
  for(const status of ['queued','failed','rejected','delivery_unknown','sent','deduplicated']) {
    const label=statusText({status,delivered:false,remote_receipt_id:null});
    assert.ok(label.startsWith(status));
    assert.ok(!label.includes('已送达'));
  }
  assert.match(statusText({status:'sent',delivered:true,remote_receipt_id:'remote'}),/已送达/);
  assert.ok(!statusText({status:'sent',delivered:true,remote_receipt_id:' '}).includes('已送达'));
  assert.ok(!statusText({status:'failed',delivered:true,remote_receipt_id:'remote'}).includes('已送达'));
});
test('notification data is escaped in original native markup and read is separate',()=>{
  const html=centerHTML({error:'<script>bad</script>',channels:[],compose:null,pending:null,items:[{
    notification_id:'a" onclick="bad',title:'<img src=x>',status:'delivery_unknown',delivered:false,
    remote_receipt_id:null,created_at:'2026-10-26T01:00:00Z',read_at:'2026-10-26T01:01:00Z'
  }]});
  assert.ok(!html.includes('<script>')); assert.ok(!html.includes('<img'));
  assert.match(html,/已读/); assert.match(html,/delivery_unknown/); assert.ok(!html.includes('已送达'));
});
test('U06/U24 actions have one owner; U12 uses own explicit notification actions',()=>{
  assert.ok(!Object.hasOwn(feature.actions,'share'));assert.ok(!Object.hasOwn(feature.actions,'mark-read'));
  for(const name of ['notification-compose','notification-send','notification-read','notifications-open'])assert.equal(typeof feature.actions[name],'function');
});

test('English notification states preserve delivery evidence requirements',()=>{
 const before=globalThis.document;
 globalThis.document={documentElement:{lang:'en'}};
 try {
  assert.match(statusText({status:'sent',delivered:false}),/not confirmed/i);
  assert.match(statusText({status:'sent',delivered:true,remote_receipt_id:'receipt'}),/Delivered/);
  assert.match(statusText({status:'delivery_unknown'}),/unknown/i);
 } finally {if(before===undefined)delete globalThis.document;else globalThis.document=before;}
});
