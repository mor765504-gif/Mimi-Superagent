"""Private candidate: actual Core Store, UDS and outbox; synthetic host and ACK."""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from adapters.notify.ui26_notifications import NotificationService, ReservedOutbox, TrustedChannels
from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
from adapters.ui26_connections import ConnectionService
from assisthub_core import schedule_reminders as sch
from assisthub_core.core_protocol import CoreClient, CoreSession
from assisthub_core.enterprise_auth.grants import AuthoritySnapshot, FencedAuthorityPort, Grant
from assisthub_core.server import CoreServer
from core.tests.test_material_authority import event, material
from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
from assisthub_core.schedule_notification import ScheduleProducer, ScheduleSources, ScheduleHost

NOW = datetime(2026,11,1,1,30,tzinfo=timezone.utc)
IDENTITY = {'authenticated':True,'principal':'owner','profile':'secretary-school','allowed_sessions':['session']}

class Source:
    active = True
    def observe(self):
        return {'configured':True,'authorized':True,'healthy':True,'target':'bot',
                'permissions':['receive'],'lifecycle_enabled':self.active}
    def activate(self, value): self.active=value

class Fallback:
    def resolve(self, identity, ref): raise AssertionError('unexpected fallback')

class Sender:
    is_connected=True
    _ws=SimpleNamespace(closed=False)
    def __init__(self, *, ambiguous=False, entered=None, release=None):
        self.calls=[]; self.ambiguous=ambiguous; self.entered=entered; self.release=release
    async def _send_proactive_markdown(self, chat, content):
        self.calls.append((chat,content))
        if self.entered is not None:
            self.entered.set()
            if not await asyncio.to_thread(self.release.wait, 8): raise RuntimeError('fixture timeout')
        if self.ambiguous: raise RuntimeError('unknown ACK fixture')
        return {'errcode':0,'headers':{'req_id':'fake-ack'}}

class ProtectedFixture(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='d225-'); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name); self.key=b'x'*32
        self.server=CoreServer(self.root/'db',self.root/'blobs',self.root/'core.sock',
            host_socket_path=self.root/'host.sock',service_scopes={},
            material_turn_verifier=TurnVerifier(self.key,owner='owner',chat='chat'))
        self.bindings=self.server.install_native_enterprise_bindings()
        self.source_adapter=Source(); self.store=self.server.store
        self.store.conn.execute('INSERT INTO ui26_source_bindings VALUES (?,?,?,?,?,?)',('owner','secretary-school','wecom','bot',1,1))
        self.store.conn.commit()
        self.connections=ConnectionService(self.store,{('owner','secretary-school'):{'wecom':self.source_adapter}},
            {('owner','secretary-school'):{'wecom':{'read','receive','disconnect'}}})
        channels=TrustedChannels(self.connections,{('owner','secretary-school'):{'fixture':{'label':'fixture','to':'chat:test','binding_target':'bot'}}})
        self.visible=True
        self.service=NotificationService(self.store,ReservedOutbox(self.root/'spool',source='ui26'),Fallback(),channels)
        for missing in ('identity_for','notification_identity_for','can_read','channel_for'):
            options=dict(identity_for=lambda selector:IDENTITY,notification_identity_for=lambda binding,row:IDENTITY,
                can_read=lambda identity,eid:True,channel_for=lambda binding,payload:'fixture')
            options[missing]=None
            with self.assertRaises(ValueError):self.server.configure_schedule_notifications(self.service,**options)
            self.assertIsNone(self.server.notification_delivery.port)
            self.assertIsInstance(self.service.sources,Fallback)
        self.quiet=None; self.now=NOW
        self.host,self.admission,self.worker=self.server.configure_native_schedule_runtime(self.service,identity_for=lambda selector:IDENTITY,
            notification_identity_for=lambda binding,row:IDENTITY,
            can_read=lambda identity,eid:self.visible and identity['principal']=='owner',
            channel_for=lambda binding,payload:'fixture',quiet_for=lambda selector:self.quiet,clock=lambda:self.now)
        self.producer=self.host.producer
        self.server.start(); self.addCleanup(self.server.stop)
        self.holder=CoreSession(self.root/'host.sock').connect(); self.addCleanup(self.holder.close)
        challenge=self.holder.material_authority('challenge',{})
        payload={'challenge':challenge,'materials':[material()],'actions':['read']}
        signed=TurnSigner(self.key,owner='owner',chat='chat').issue(event(),'material_issue',payload)
        self.native=self.holder.material_authority('issue',{'payload':payload,'credential':signed})
        self.authority=FencedAuthorityPort(AuthoritySnapshot('owner',True,()),self.store.notification_fence)
        self.bindings.register(self.native,customer='customer',principal='owner',session='session',generation=1,role='owner',authority=self.authority)
        made=self.store.command('record_event',{'title':'fixture','kind':'SEMI_FIXED',
            'starts_at':'2026-11-01T02:00:00+00:00','ends_at':'2026-11-01T03:00:00+00:00'},NOW)
        self.event=made['event']; self.assertTrue(made['applied'])
        result=self.server.schedule_admission.queue(self.native['selector'],self.event['event_id'],self.event['version'],3600,'chat:test',NOW)
        self.job_id=result['job_id']
        with self.store._lock:
            self.payload=json.loads(self.store.conn.execute('SELECT payload_json FROM jobs WHERE id=?',(self.job_id,)).fetchone()[0])
    def step(self):
        from assisthub_core import jobs
        with patch.object(jobs,'_now',side_effect=lambda:self.now):
            return CoreClient(self.root/'host.sock').call('ui26_schedule_worker',{'operation':'step','args':{}})
    def enqueue(self):
        result=self.step();self.assertEqual((result['status'],result['reason']),('done','enqueued'))
        data=json.loads(self.store.conn.execute('SELECT result_json FROM jobs WHERE id=?',(self.job_id,)).fetchone()[0])
        mid=data['item']['outbox_id']
        grant=Grant('customer','owner','owner','notification',mid,'notification.send',datetime.now(timezone.utc)+timedelta(hours=1),False)
        self.authority.replace(AuthoritySnapshot('owner',True,(grant,)))
        return mid
    def consume(self,sender):
        with patch.dict(os.environ,{'ASSISTHUB_CORE_HOST_SOCKET':str(self.root/'host.sock'),'ASSISTHUB_DB_PATH':str(self.root/'db')}):
            asyncio.run(OutboxConsumer(self.root/'spool',lambda:sender).process_once())
    def receipt(self,mid,folder):
        return json.loads((self.root/'spool'/folder/(mid+'.receipt.json')).read_text())
