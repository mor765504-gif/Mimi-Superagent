import unittest
from adapters.secretary_school.ics_provider import ICSProvider


def calendar(*events):
    return 'BEGIN:VCALENDAR\r\nVERSION:2.0\r\n'+''.join(
        'BEGIN:VEVENT\r\n'+event+'\r\nEND:VEVENT\r\n' for event in events)+'END:VCALENDAR\r\n'


def provider(text, **kw):
    return ICSProvider(text,site_ref='example-university',account_ref='student',term_ref='2026',
                       course_ref='CS1',cohort_ref='B',**kw)


class ICSTests(unittest.TestCase):
    def test_recurring_update_cancellation_and_duplicate_import(self):
        base='UID:lecture\r\nSEQUENCE:1\r\nDTSTAMP:20261001T000000Z\r\nDTSTART:20261007T040000Z\r\nDTEND:20261007T050000Z\r\nRRULE:FREQ=WEEKLY;COUNT=3\r\nSUMMARY:Lecture'
        move='UID:lecture\r\nRECURRENCE-ID:20261014T040000Z\r\nSEQUENCE:2\r\nDTSTART:20261014T060000Z\r\nDTEND:20261014T070000Z'
        cancel='UID:lecture\r\nRECURRENCE-ID:20261021T040000Z\r\nSEQUENCE:3\r\nSTATUS:CANCELLED'
        result=provider(calendar(base,move,cancel,base)).read_timetable()
        self.assertEqual(result.status,'ok',result.gaps)
        self.assertEqual(len(result.observations),3)
        dates={o.data['recurrence_id']:o for o in result.observations}
        self.assertEqual(dates['2026-10-14T04:00:00+00:00'].data['start_at'],'2026-10-14T06:00:00+00:00')
        self.assertEqual(dates['2026-10-21T04:00:00+00:00'].data['status'],'cancelled')
        self.assertEqual(provider(calendar(base,move,cancel)).read_timetable(),result)
        earlier=provider(calendar(base)).read_timetable()
        self.assertEqual({o.ref.identity_key for o in earlier.observations},{o.ref.identity_key for o in result.observations})

    def test_version_order_not_arrival_order_and_conflicting_revision(self):
        old='UID:x\r\nSEQUENCE:1\r\nDTSTART:20261007T040000Z'
        new='UID:x\r\nSEQUENCE:2\r\nDTSTART:20261007T050000Z'
        self.assertEqual(provider(calendar(old,new)).read_timetable(),provider(calendar(new,old)).read_timetable())
        self.assertEqual(provider(calendar(old,new)).read_timetable().observations[0].data['start_at'],'2026-10-07T05:00:00+00:00')
        conflict=new.replace('050000','060000')
        result=provider(calendar(new,conflict)).read_timetable()
        self.assertEqual(result.status,'partial'); self.assertEqual(result.observations,())

    def test_dates_timezone_exdate_rdate_folding_and_unknowns(self):
        text=calendar('UID:all\r\nDTSTART;VALUE=DATE:20261007\r\nDTEND;VALUE=DATE:20261008\r\nRRULE:FREQ=DAILY;COUNT=3\r\nEXDATE;VALUE=DATE:20261008\r\nRDATE;VALUE=DATE:20261012\r\nSUMMARY:Long\r\n name',
            'UID:z\r\nDTSTART;TZID=Asia/Kuala_Lumpur:20261007T120000\r\nDTEND;TZID=Asia/Kuala_Lumpur:20261007T130000')
        r=provider(text).read_timetable(); self.assertEqual(r.status,'ok',r.gaps)
        self.assertEqual(len(r.observations),5)
        self.assertEqual(len([o for o in r.observations if o.data['status']=='cancelled']),1)
        self.assertEqual([o for o in r.observations if o.data['uid']=='all'][0].data['summary'],'Longname')
        for event in ('UID:f\r\nDTSTART:20261007T120000',
                'UID:unsupported\r\nDTSTART:20261007T040000Z\r\nRRULE:FREQ=HOURLY;COUNT=2',
                'DTSTART:20261007T040000Z'):
            r=provider(calendar(event)).read_timetable()
            self.assertEqual(r.status,'partial'); self.assertTrue(r.gaps); self.assertEqual(r.observations,())

    def test_unbounded_recurrence_requires_window_and_master_cancel(self):
        event='UID:x\r\nDTSTART:20261007T040000Z\r\nRRULE:FREQ=DAILY'
        self.assertEqual(provider(calendar(event)).read_timetable().status,'partial')
        p=provider(calendar(event),window_start='2026-10-07',window_end='2026-10-09')
        self.assertEqual(len(p.read_timetable().observations),2)
        cancelled=event+'\r\nSEQUENCE:2\r\nSTATUS:CANCELLED'
        r=provider(calendar(event,cancelled),window_start='2026-10-07',window_end='2026-10-09').read_timetable()
        self.assertTrue(all(o.data['status']=='cancelled' for o in r.observations))

    def test_month_end_weekdays_DST_and_malformed_intervals(self):
        text=calendar('UID:month\r\nDTSTART;VALUE=DATE:20260131\r\nRRULE:FREQ=MONTHLY;COUNT=3',
            'UID:week\r\nDTSTART:20261005T040000Z\r\nRRULE:FREQ=WEEKLY;BYDAY=MO,WE;COUNT=4')
        r=provider(text).read_timetable();self.assertEqual(r.status,'ok',r.gaps)
        self.assertEqual([o.data['start_at'] for o in r.observations if o.data['uid']=='month'],
                         ['2026-01-31','2026-03-31','2026-05-31'])
        self.assertEqual(len([o for o in r.observations if o.data['uid']=='week']),4)
        for event in ('UID:dst\r\nDTSTART;TZID=America/New_York:20261101T013000',
                      'UID:bad\r\nDTSTART:20261007T050000Z\r\nDTEND:20261007T040000Z',
                      'UID:range\r\nRECURRENCE-ID;RANGE=THISANDFUTURE:20261007T040000Z\r\nDTSTART:20261007T040000Z'):
            r=provider(calendar(event)).read_timetable();self.assertEqual(r.status,'partial')
            self.assertEqual(r.observations,())

    def test_exdate_and_uid_only_cancellation_emit_same_identity_tombstones(self):
        base='UID:x\r\nSEQUENCE:1\r\nDTSTART:20261007T040000Z\r\nRRULE:FREQ=DAILY;COUNT=2'
        original=provider(calendar(base)).read_timetable()
        changed=provider(calendar(base+'\r\nEXDATE:20261008T040000Z')).read_timetable()
        self.assertEqual({o.ref.identity_key for o in original.observations},
                         {o.ref.identity_key for o in changed.observations})
        self.assertEqual([o.data['status'] for o in changed.observations],['confirmed','cancelled'])
        active=provider(calendar('UID:single\r\nDTSTART:20261007T040000Z')).read_timetable()
        cancelled=provider(calendar('UID:single\r\nSEQUENCE:2\r\nSTATUS:CANCELLED')).read_timetable()
        self.assertEqual(cancelled.status,'ok',cancelled.gaps)
        self.assertEqual(cancelled.observations[0].ref,active.observations[0].ref)
        self.assertEqual(cancelled.observations[0].data['status'],'cancelled')
        self.assertIsNone(cancelled.observations[0].data['start_at'])
