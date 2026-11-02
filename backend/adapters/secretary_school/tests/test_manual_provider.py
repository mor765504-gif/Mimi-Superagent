import unittest
from dataclasses import replace
from adapters.capability_contracts import MaterialRef, EvidenceItem
from adapters.secretary_school.identity import SchoolObjectRef
from adapters.secretary_school.manual_provider import ManualProvider


def material(mime='application/pdf'):
    return MaterialRef({'upload_id':'synthetic-upload'},'r1','a'*64,mime,'upload',
                       'blob:'+'a'*64,'2026-10-07T04:00:00Z',(), 'original')


def evidence(mat=None):
    return EvidenceItem('e1',mat or material(),None,'Group B deadline is 12 October.',
                        'original','en','course:CS1',None,None,'2026-10-07T04:00:00Z',())


class ManualTests(unittest.TestCase):
    def test_pdf_image_text_preserve_exact_refs(self):
        ref=SchoolObjectRef('university.example','student','2026','CS1','upload','u1','B')
        for mime in ('application/pdf','image/png','text/plain'):
            mat=material(mime); ev=evidence(mat)
            p=ManualProvider(ref,mat,(ev,),category='assignment',facts={'due_at':'2026-10-12'})
            result=p.read_assignments()
            self.assertEqual(result.status,'ok')
            obs=result.observations[0]
            self.assertIs(obs.material_refs[0],mat)
            self.assertIs(obs.evidence_items[0],ev)
            self.assertFalse(obs.data['official'])
            self.assertEqual(obs.data['due_at'],'2026-10-12')
            self.assertEqual(p.read_assignments(),result)

    def test_no_invented_evidence_or_official_status(self):
        ref=SchoolObjectRef('s','a',None,'C','upload','u')
        for mat, evs, facts in ((material(),(),{}),
                (material(),(evidence(replace(material(),sha256='b'*64)),),{}),
                (material(),(evidence(),),{'official':True}),
                (material('application/zip'),(evidence(material('application/zip')),),{})):
            with self.assertRaises(ValueError): ManualProvider(ref,mat,evs,facts=facts)
        p=ManualProvider(ref,material(),(evidence(),))
        self.assertEqual(p.read_attendance().status,'unavailable')
