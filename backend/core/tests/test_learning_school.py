from assisthub_core import contracts
import json
from pathlib import Path
import tempfile
import unittest
from datetime import datetime, timezone, timedelta

from assisthub_core.store import Store
from assisthub_core.learning.service import LearningService, LearningError
from assisthub_core.learning.contracts import digest


class LearningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / 'core.db'
        self.blobs = Path(self.tmp.name) / 'blobs'
        self.store = Store(self.db, self.blobs)
        self.addCleanup(lambda: self.store.close())
        self.now = datetime(2026, 9, 30, tzinfo=timezone.utc)
        self.core = LearningService(self.store, 'owner', clock=lambda: self.now)
        self.units = [dict(unit_ref='p0', locator={'format':'pdf','page_index':0}, text='Meeting agenda. 会议议程需要提前准备。'),
                      dict(unit_ref='p1', locator={'format':'pdf','page_index':1}, text='Keep decisions and exceptions. 保留决定和例外。')]
        for unit in self.units:
            unit['locator'].update(content_format='markdown',converter='fixture-converter',text_hash=digest(unit['text']))
        self.core.register_artifact('book', 'rev1', '会议手册', 'Alice', self.units, aliases=['Meeting Handbook'])

    def test_legacy_plain_pdf_requires_reenrollment_before_claim(self):
        import copy
        units=copy.deepcopy(self.units)
        for unit in units:
            for key in ('content_format','converter','text_hash'):unit['locator'].pop(key)
        self.core.register_artifact('legacy','rev1','Old PDF','',units)
        key=self.core.trusted_enrollment(sender='owner',profile='secretary-school',event_id='old',
            text='/school enroll old',artifact_ref='legacy')
        eid=self.core.call('enroll',{'request_key':key})['enrollment_id']
        with self.assertRaisesRegex(LearningError,'pdf_markdown_reenrollment_required'):self.claim(eid)
        self.assertEqual(self.core.call('read_enrollment',{'enrollment_id':eid})['read_units'],[])
        self.assertEqual(self.store.conn.execute('SELECT sum(attempts) FROM jobs').fetchone()[0],0)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM school_units WHERE artifact_ref=?',('legacy',)).fetchone()[0],2)

    def test_pdf_markdown_hash_mismatch_refused_before_claim(self):
        eid=self.enroll()
        unit=self.store.conn.execute('SELECT locator_json FROM school_units WHERE unit_ref=?',('p0',)).fetchone()
        locator=json.loads(unit[0]);locator['text_hash']='changed'
        self.store.conn.execute('UPDATE school_units SET locator_json=? WHERE unit_ref=?',(json.dumps(locator),'p0'))
        with self.assertRaisesRegex(LearningError,'pdf_markdown_reenrollment_required'):self.claim(eid)
        self.assertEqual(self.store.conn.execute('SELECT sum(attempts) FROM jobs').fetchone()[0],0)

    def test_same_revision_changed_markdown_manifest_cannot_overwrite_progress(self):
        import copy
        eid=self.enroll();self.commit(self.claim(eid))
        changed=copy.deepcopy(self.units);changed[0]['text']='Different conversion'
        changed[0]['locator']['text_hash']=digest(changed[0]['text'])
        with self.assertRaisesRegex(LearningError,'revision_manifest_changed'):
            self.core.register_artifact('book','rev1','会议手册','Alice',changed)
        self.assertEqual(self.core.call('read_enrollment',{'enrollment_id':eid})['read_units'],['p0'])
        row=self.store.conn.execute('SELECT blob_hash FROM school_units WHERE unit_ref=?',('p0',)).fetchone()
        self.assertEqual(row[0],digest(self.units[0]['text']))

    def enroll(self, event='event1', selection=None):
        key = self.core.trusted_enrollment(sender='owner', profile='secretary-school', event_id=event,
            text='/school enroll 学习秘书工作', artifact_ref='book', selection=selection)
        return self.core.call('enroll', {'request_key':key})['enrollment_id']

    def claim(self, eid, **args):
        return self.core.call('claim_unit', dict(enrollment_id=eid, **args))

    def commit(self, claim, **overrides):
        note = dict(source_ref='book', locator=claim['locator'], author_claim='Reported advice',
                    supporting_excerpt='Meeting agenda.', method=None, conditions=None, exceptions=None,
                    example=None, secretary_application_proposal='Proposed agenda workflow',
                    disagreements=[], unknowns=['Effectiveness not tested'])
        args = dict(enrollment_id=claim['enrollment_id'], unit_ref=claim['unit_ref'],
                    attempt_id=claim['attempt_id'], operation_id=claim['operation_id'],
                    note=note, status='ok', evidence=[], usage_refs=['usage-1'])
        args.update(overrides)
        return self.core.call('commit_unit', args)

    def test_upload_and_chat_do_not_enroll_and_model_cannot_authorize(self):
        self.assertEqual(self.store.conn.execute('select count(*) from school_enrollments').fetchone()[0], 0)
        self.assertIsNone(self.core.trusted_enrollment(sender='owner', profile='secretary-school', event_id='chat', text='nice book', artifact_ref='book'))
        for operation, args in [('enroll', {'request_key':'user approved'}), ('trusted_enrollment', {}), ('register_artifact', {})]:
            with self.assertRaises(LearningError): self.core.call(operation, args)
        with self.assertRaises(LearningError):
            self.core.trusted_enrollment(sender='other', profile='secretary-school', event_id='x', text='/school enroll yes', artifact_ref='book')
        with self.assertRaises(LearningError):
            self.core.trusted_enrollment(sender='owner', profile='frugal', event_id='x', text='/school enroll yes', artifact_ref='book')

    def test_grant_binds_revision_range_and_identity(self):
        eid = self.enroll(selection=['p1'])
        self.assertEqual(self.claim(eid)['unit_ref'], 'p1')
        with self.assertRaises(LearningError): self.claim(eid, unit_ref='p0')
        other = LearningService(self.store, 'other')
        with self.assertRaises(LearningError): other.call('read_enrollment', {'enrollment_id':eid})
        self.core.register_artifact('book', 'rev2', '新版', 'Alice', self.units)
        with self.assertRaises(LearningError): self.claim(eid)
        self.assertEqual(self.core.call('read_enrollment', {'enrollment_id':eid})['state'], 'stale')

    def test_crash_lease_expiry_stale_attempt_and_restart(self):
        eid = self.enroll()
        old = self.claim(eid)
        self.assertEqual(old['unit_ref'], 'p0')
        self.assertEqual(self.claim(eid)['status'], 'busy')
        self.now += timedelta(seconds=301)
        new = self.claim(eid)
        with self.assertRaises(LearningError): self.commit(old)
        self.commit(new)
        self.assertTrue(self.commit(new)['duplicate'])
        self.assertEqual(self.store.conn.execute('select count(*) from school_records').fetchone()[0], 1)
        self.store.close()
        self.store = Store(self.db, self.blobs)
        self.core = LearningService(self.store, 'owner', clock=lambda: self.now)
        self.assertEqual(self.claim(eid)['unit_ref'], 'p1')
        self.assertFalse(self.core.call('read_enrollment', {'enrollment_id':eid})['book_complete'])

    def test_quote_validation_and_unknown_never_advance(self):
        eid = self.enroll()
        claim = self.claim(eid)
        with self.assertRaises(LearningError): self.commit(claim, note={'supporting_excerpt':'invented'})
        self.commit(claim, status='unknown', note=None)
        self.assertEqual(self.core.call('read_enrollment', {'enrollment_id':eid})['read_units'], [])
        self.assertEqual(self.claim(eid)['unit_ref'], 'p0')

    def test_recall_normalization_author_alias_and_revocation(self):
        eid = self.enroll()
        self.commit(self.claim(eid))
        for query in ['会议', 'ＡＬＩＣＥ', 'Meeting Handbook', 'agenda']:
            result = self.core.call('query_records', {'query':query})
            self.assertEqual(len(result['records']), 1, query)
            self.assertEqual(result['records'][0]['locator']['page_index'], 0)
        self.assertEqual(LearningService(self.store, 'other').call('query_records', {'query':'会议'})['records'], [])
        self.core.call('manage', {'enrollment_id':eid, 'operation':'revoke'})
        self.assertEqual(self.core.call('query_records', {'query':'会议'})['records'], [])
        with self.assertRaises(LearningError): self.claim(eid)

    def test_revoke_pause_and_revision_change_fence_inflight(self):
        for mutation in ('revoke', 'pause', 'revision'):
            with self.subTest(mutation=mutation):
                eid = self.enroll(event=mutation)
                claim = self.claim(eid)
                if mutation == 'revision':
                    self.core.register_artifact('book', 'new-revision', 'New', 'Alice', self.units)
                else:
                    self.core.call('manage', {'enrollment_id':eid, 'operation':mutation})
                with self.assertRaises(LearningError): self.commit(claim)
                self.assertEqual(self.store.conn.execute('select count(*) from school_records').fetchone()[0], 0)

    def test_revoke_between_file_read_and_second_transaction(self):
        eid = self.enroll()
        claim = self.claim(eid)
        original = self.core._text
        def racing_read(blob):
            self.assertFalse(self.store.conn.in_transaction)
            text = original(blob)
            self.core.call('manage', {'enrollment_id':eid, 'operation':'revoke'})
            return text
        self.core._text = racing_read
        with self.assertRaises(LearningError): self.commit(claim)
        self.assertEqual(self.store.conn.execute('select count(*) from school_records').fetchone()[0], 0)

    def test_replayed_commit_changed_payload_rejected(self):
        eid = self.enroll()
        claim = self.claim(eid)
        self.commit(claim)
        for changes in ({'status':'unknown'}, {'usage_refs':['other-usage']}, {'note':{'author_claim':'changed'}}):
            with self.subTest(changes=changes):
                with self.assertRaises(LearningError): self.commit(claim, **changes)
        saved = json.loads(self.store.conn.execute('select note_json from school_records').fetchone()[0])
        self.assertEqual(saved['author_claim'], 'Reported advice')

    def test_unknown_and_partial_replay_idempotency(self):
        eid = self.enroll()
        for status in ('unknown','partial'):
            claim = self.claim(eid)
            self.commit(claim, status=status, note=None, unknowns=['missing evidence'])
            self.assertTrue(self.commit(claim, status=status, note=None, unknowns=['missing evidence'])['duplicate'])
            with self.assertRaises(LearningError): self.commit(claim, status=status, note=None, usage_refs=['different'])
        progress = self.core.call('read_enrollment', {'enrollment_id':eid})
        self.assertEqual(progress['last_unknowns'], ['missing evidence'])
        self.assertEqual(progress['usage_refs'], ['usage-1'])
        self.assertEqual(self.store.conn.execute('select count(*) from school_attempts').fetchone()[0],2)
        self.assertEqual(progress['read_units'], [])

    def test_conflicts_coexist_and_partial_range_not_whole_book(self):
        eid = self.enroll(selection=['p0'])
        self.commit(self.claim(eid))
        progress = self.core.call('read_enrollment', {'enrollment_id':eid})
        self.assertTrue(progress['range_complete'])
        self.assertFalse(progress['book_complete'])
        self.core.register_artifact('other-book', 'r2', 'Other view', 'Bob', self.units)
        key = self.core.trusted_enrollment(sender='owner', profile='secretary-school', event_id='other',
            text='/school enroll compare', artifact_ref='other-book')
        other = self.core.call('enroll', {'request_key':key})['enrollment_id']
        claim = self.claim(other)
        note=dict(source_ref='other-book', locator=claim['locator'], author_claim='Opposing advice',
                  supporting_excerpt='Meeting agenda.', method=None, conditions=None, exceptions=None,
                  example=None, secretary_application_proposal='Optional alternative',
                  disagreements=['Other view conflicts on preparation'], unknowns=['Not resolved'])
        self.commit(claim, note=note)
        records = self.core.call('query_records', {'query':'Meeting agenda'})['records']
        self.assertEqual(len(records),2)
        self.assertEqual({r['note']['author_claim'] for r in records}, {'Reported advice','Opposing advice'})

    def test_recall_matches_outside_transaction_and_rechecks_revocation(self):
        from unittest.mock import patch
        import assisthub_core.learning.service as module
        eid = self.enroll()
        self.commit(self.claim(eid))
        original = module.normalized
        revoked = []
        def revoke_during_match(value):
            self.assertFalse(self.store.conn.in_transaction)
            if not revoked:
                revoked.append(True)
                self.core.call('manage', {'enrollment_id':eid, 'operation':'revoke'})
            return original(value)
        with patch.object(module, 'normalized', revoke_during_match):
            result = self.core.call('query_records', {'query':'Meeting agenda'})
        self.assertEqual(result['records'], [])

    def test_failed_transaction_rolls_back_note_and_progress(self):
        eid = self.enroll()
        claim = self.claim(eid)
        self.store.conn.execute("CREATE TEMP TRIGGER fail_school_record BEFORE INSERT ON school_records BEGIN SELECT RAISE(ABORT, 'simulated failure'); END")
        import sqlite3
        with self.assertRaises(sqlite3.IntegrityError): self.commit(claim)
        self.assertEqual(self.store.conn.execute('select count(*) from school_attempts').fetchone()[0], 0)
        self.assertEqual(self.store.conn.execute('select count(*) from school_records').fetchone()[0], 0)
        self.store.conn.execute('DROP TRIGGER fail_school_record')
        self.commit(claim)
        self.assertEqual(self.core.call('read_enrollment', {'enrollment_id':eid})['read_units'], ['p0'])

    def test_trusted_chinese_command_binds_current_file(self):
        key = self.core.trusted_enrollment(sender='owner', profile='secretary-school', event_id='chinese',
            text='把这本书给你学：会议准备', artifact_ref='book')
        eid = self.core.call('enroll', {'request_key':key})['enrollment_id']
        self.assertEqual(self.claim(eid)['source_ref'], 'book')
        with self.assertRaises(LearningError):
            self.core.trusted_enrollment(sender='owner', profile='secretary-school', event_id='chinese',
                text='把这本书给你学：别的目标', artifact_ref='book')

    def test_v8_unchanged_and_fts_probe(self):
        self.assertEqual(self.store.conn.execute("select value from schema_meta where key='schema_version'").fetchone()[0], str(contracts.SCHEMA_VERSION))
        self.store.conn.execute('CREATE VIRTUAL TABLE temp.fts_probe USING fts5(text)')
        self.store.conn.execute('DROP TABLE temp.fts_probe')

if __name__ == '__main__': unittest.main()
