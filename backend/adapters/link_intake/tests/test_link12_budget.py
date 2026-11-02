import importlib
import importlib.util
import unittest
from datetime import datetime,timedelta,timezone
from adapters.link_intake.contracts import Candidate,LinkResolution
from adapters.link_intake.locators import EphemeralLocators
from adapters.link_intake.retention import HostBinding


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime.now(timezone.utc);self.end=(self.now+timedelta(minutes=5)).isoformat()
        self.binding=HostBinding('budget','budget','budget')
        self.locators=EphemeralLocators(self.binding)
    def candidate(self,name,kind,url):
        mime={'image':'image/png','audio':'audio/mpeg','video':'video/mp4','web':'text/html'}[kind]
        return Candidate(name,kind,mime,name,self.locators.issue(url,self.end),self.end)
    def plan(self,candidates,**kw):
        name='adapters.link_intake.completeness'
        self.assertIsNotNone(importlib.util.find_spec(name),'logical candidate budget missing')
        module=importlib.import_module(name)
        resolution=LinkResolution('tiktok','12345','https://www.tiktok.com/@example/video/12345','video',
            None,None,None,'public',self.now.isoformat(),self.end,tuple(candidates))
        return module.plan_candidates(resolution,self.locators,self.binding,**kw)

    def test_photo_set_sixteen_images_and_music_are_all_kept(self):
        rows=[self.candidate('image_'+str(i),'image','https://cdn.example.org/'+str(i)+'.png') for i in range(16)]
        rows.append(self.candidate('music','audio','https://cdn.example.org/music.mp3'))
        plan=self.plan(rows)
        self.assertEqual(len(plan['selected']),17)
        self.assertEqual(plan['omitted'],[])

    def test_evidence_budget_does_not_consume_content_slots(self):
        rows=[self.candidate('image_'+str(i),'image','https://cdn.example.org/'+str(i)+'.png') for i in range(32)]
        rows.append(self.candidate('page','web','https://example.org/page'))
        plan=self.plan(rows)
        self.assertEqual(len(plan['selected']),33)
        self.assertEqual(plan['omitted'],[])

    def test_renditions_select_one_asset_but_semantic_positions_stay_distinct(self):
        rows=[self.candidate('small','image','https://cdn.example.org/a-small.png'),
              self.candidate('large','image','https://cdn.example.org/a-large.png'),
              self.candidate('second-position','image','https://cdn.example.org/a-large.png')]
        hints={'small':{'asset_id':'position-1','role':'content','priority':1},
               'large':{'asset_id':'position-1','role':'content','priority':2},
               'second-position':{'asset_id':'position-2','role':'content','priority':2}}
        plan=self.plan(rows,hints=hints)
        self.assertEqual([c.candidate_id for c in plan['selected']],['large','second-position'])
        self.assertEqual(plan['omitted'],[])

    def test_budget_overflow_retains_selected_assets_and_names_missing_ones(self):
        rows=[self.candidate('image_'+str(i),'image','https://cdn.example.org/'+str(i)+'.png') for i in range(35)]
        plan=self.plan(rows)
        self.assertEqual(len(plan['selected']),32)
        self.assertEqual(plan['omitted'],['image_32','image_33','image_34'])
        self.assertIn('content_asset_limit',plan['missing_reasons'])
        self.assertEqual(plan.get('expected_counts'),{'content':35,'evidence':0,'cover':0})

    def test_untrusted_unknown_hint_cannot_remove_an_asset(self):
        rows=[self.candidate('image','image','https://cdn.example.org/a.png')]
        self.assertIsNotNone(importlib.util.find_spec('adapters.link_intake.completeness'),'logical candidate budget missing')
        with self.assertRaises(ValueError):self.plan(rows,hints={'absent':{'asset_id':'x','role':'content','priority':1}})
