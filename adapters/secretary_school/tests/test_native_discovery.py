import json
import os
from pathlib import Path
import tempfile
import unittest

from adapters.secretary_school.discovery import HermesDiscovery
from adapters.secretary_school.publisher import LocalPublisher
from adapters.secretary_school.skills import candidate
from adapters.secretary_school.tests.test_skill_candidates import document


@unittest.skipUnless(os.environ.get('P56_NATIVE_PYTHON') and os.environ.get('HERMES_SOURCE_ROOT'),
                     'P56_NATIVE_PYTHON/HERMES_SOURCE_ROOT not provided; needs a real Hermes install')
class NativeDiscoveryTests(unittest.TestCase):
    def test_actual_hermes_list_view_current_only_same_content_shadow_revoke(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as temp:
            root=Path(temp).resolve(); published=root/'published';published.mkdir()
            home=root/'target';home.mkdir()
            (home/'skills').mkdir()
            # Reading this as a file would fail even for a privileged test user.
            # School publications need no target secrets, so it must stay unread.
            (home/'.env').mkdir()
            (home/'config.yaml').write_text(json.dumps({'skills':{'external_dirs':[str(published/'mimi-secretary/view')]},
                'auxiliary':{'background_review':{'enabled':False}},'curator':{'enabled':False}}))
            discovery=HermesDiscovery(published,{'mimi-secretary':home},python=os.environ['P56_NATIVE_PYTHON'],
                hermes_source=os.environ['HERMES_SOURCE_ROOT'])
            publisher=LocalPublisher(published,['mimi-secretary'],discovery,school_uid=os.geteuid()+10000)
            def plan(version):
                draft=candidate(document(),version);draft.update(sources={},validation={})
                return {'skill_id':'meeting-brief','targets':[{'profile':'mimi-secretary','version':version,'content_hash':draft['content_hash'],'candidate':draft}]}
            self.assertEqual(publisher.apply(plan(1))['status'],'ok')
            self.assertEqual(discovery.reload_view('mimi-secretary','meeting-brief')['version'],1)
            self.assertEqual(publisher.apply(plan(2))['status'],'ok')
            probe=discovery._probe('mimi-secretary','meeting-brief')
            self.assertEqual(probe['readiness_status'],'available')
            self.assertFalse(probe['setup_needed'])
            self.assertEqual(probe['names'].count('meeting-brief'),1)
            self.assertNotIn('1',probe['names']);self.assertNotIn('current',probe['names'])
            skill=published/'mimi-secretary/view/meeting-brief/SKILL.md'
            original=skill.read_text()
            original_mode=skill.stat().st_mode & 0o777
            skill.chmod(0o600)
            skill.write_text(original.replace('description:',
                'required_environment_variables:\n  - PRIVATE_TARGET_TOKEN\ndescription:',1))
            self.assertFalse(discovery._probe('mimi-secretary','meeting-brief')['view_available'])
            with self.assertRaisesRegex(ValueError,'native_skill_readback_mismatch'):
                discovery.reload_view('mimi-secretary','meeting-brief')
            skill.write_text(original)
            skill.chmod(original_mode)
            # Exact same content elsewhere is still a shadow by source path.
            shadow=home/'skills/other-name';shadow.mkdir()
            (shadow/'SKILL.md').write_text((published/'mimi-secretary/view/meeting-brief/SKILL.md').read_text())
            self.assertTrue(discovery.shadowed('mimi-secretary','meeting-brief'))
            (shadow/'SKILL.md').unlink();shadow.rmdir()
            publisher.quarantine('mimi-secretary','meeting-brief')
            self.assertFalse(discovery._probe('mimi-secretary','meeting-brief')['listed'])
            self.assertTrue((published/'mimi-secretary/meeting-brief/current').is_symlink())
            for base, dirs, files in os.walk(root):os.chmod(base,0o755)
