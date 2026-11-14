import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from attendance.query import compute_course_view, get_my_attendance_codes

class Liveness(unittest.TestCase):
    def test_AP7_F03_superseded_verified_row_is_filtered(self):
        row=dict(activity_type='Tutorial',tutorial_group='3',attendance_code='OLD',status='verified',confidence=1,source_kind='moodle_text',source_live=False)
        for status, expected in [('pending','candidate_found'),('resource_unreadable','resource_unreadable'),('not_attendance','extraction_ambiguous')]:
            asset=dict(source_kind='moodle_text',fetch_status='fetched',extraction_status=status)
            view=compute_course_view('TEST',1,[dict(activity_type='Tutorial',tutorial_group='3')],[row],[asset],[],[{}])
            self.assertEqual(view['state'],expected)
            self.assertIsNone(view['attendance_code'])
    def test_current_fact_keeps_original_evidence(self):
        row=dict(activity_type='Tutorial',tutorial_group='3',attendance_code='CURRENT',status='verified',confidence=1,source_kind='moodle_text',source_live=True)
        view=compute_course_view('TEST',1,[dict(activity_type='Tutorial',tutorial_group='3')],[row],[],[],[])
        self.assertEqual(view['state'],'code_verified')
        self.assertEqual(view['attendance_code'],'CURRENT')
if __name__=='__main__':unittest.main()
