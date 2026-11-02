import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch
from adapters.multimodal.production import MaterialRegistry

ROOT=Path(__file__).resolve().parents[5]
spec=importlib.util.spec_from_file_location('i0_school',ROOT/'deploy/hermes/plugins/school_ingress/__init__.py')
school=importlib.util.module_from_spec(spec);sys.modules[spec.name]=school;spec.loader.exec_module(school)

class IngressTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve();self.blobs=self.root/'blobs';self.blobs.mkdir(mode=0o700)
        self.registry=MaterialRegistry(self.blobs,'ou_synthetic')
        self.who=dict(sender='ou_synthetic',chat='oc_synthetic',profile='secretary-school',event_id='msg1')
        self.config=dict(SCHOOL_OWNER_ID=self.who['sender'],SCHOOL_CHAT_ID=self.who['chat'])
        school._events.clear();school._results.clear()

    def test_exact_prefixes_require_current_authenticated_turn(self):
        for name in ('mcp__multimodal__inspect_media','mcp__moodle-core__search_moodle'):
            with patch.object(school,'_current_event',return_value=self.who) as auth:
                self.assertIsNone(school.pre_tool_call(tool_name=name,args={'query':'A2'}));auth.assert_called_once()
            with patch.object(school,'_current_event',side_effect=ValueError()):
                self.assertEqual(school.pre_tool_call(tool_name=name)['action'],'block')
        for name in ('mcp__moodle_core__search_moodle','mcp__multimodal_evil__inspect_media','mcp__grounding__time_now'):
            self.assertEqual(school.pre_tool_call(tool_name=name)['action'],'block')

    def test_native_media_registered_and_model_receives_only_refs(self):
        files=[]
        for suffix in ('.png','.wav','.mp4'):
            p=self.root/('synthetic'+suffix);p.write_bytes(b'synthetic-media-'+suffix.encode());files.append(str(p))
        event=NS(source=NS(user_id=self.who['sender'],chat_id=self.who['chat'],platform=NS(value='lark')),
                 message_id='msg1',text='please read',media_urls=files,media_types=['image','audio','video'],internal=False)
        with patch.object(school,'binding',return_value=self.config),patch.object(school,'_native_profile',return_value='school'),patch.object(school,'_material_registry',return_value=self.registry,create=True),patch.object(school,'_multimodal_outbound_active',return_value=True):
            self.assertIsNone(school.pre_gateway_dispatch(event=event))
            record=school._events[school._event_key(self.who)][1]
            self.assertEqual(len(record['materials']),3)
            from adapters.capability_contracts import MaterialRef
            self.assertEqual([self.registry.row(MaterialRef.from_dict(r))['category'] for r in record['materials']],['image','audio','video'])
            self.assertEqual(event.media_urls,[])
            with patch.object(school,'_current_event',return_value=record):
                context=school.pre_llm_call()['context']
            self.assertIn('blob_ref',context)
            for path in files:self.assertNotIn(path,context)

    def test_wrong_chat_rejected_before_registry_or_file_read(self):
        event=NS(source=NS(user_id='other',chat_id='other',platform=NS(value='lark')),message_id='m',internal=False)
        with patch.object(school,'binding',return_value=self.config),patch.object(school,'_native_profile',return_value='school'),patch.object(school,'_material_registry',create=True) as loader:
            self.assertEqual(school.pre_gateway_dispatch(event=event)['action'],'skip');loader.assert_not_called()

    def test_registry_loader_uses_only_projection_and_checks_owner_chat(self):
        from adapters.multimodal.production import load_ingress_registry
        host=self.root/'host.json'
        host.write_text(json.dumps({'owner':'ou_synthetic','chat':'oc_synthetic','blob_root':str(self.blobs)}));host.chmod(0o640)
        self.assertEqual(load_ingress_registry(host,owner='ou_synthetic',chat='oc_synthetic').root,self.blobs)
        with self.assertRaises(PermissionError):load_ingress_registry(host,owner='other',chat='oc_synthetic')
        host.chmod(0o666)
        with self.assertRaises(ValueError):load_ingress_registry(host,owner='ou_synthetic',chat='oc_synthetic')

    def test_duplicate_native_dispatch_same_object_keeps_same_refs(self):
        p=self.root/'screen.png';p.write_bytes(b'synthetic screenshot')
        event=NS(source=NS(user_id=self.who['sender'],chat_id=self.who['chat'],platform=NS(value='lark')),
                 message_id='msg1',text='read',media_urls=[str(p)],internal=False)
        with patch.object(school,'binding',return_value=self.config),patch.object(school,'_native_profile',return_value='school'),patch.object(school,'_material_registry',return_value=self.registry):
            self.assertIsNone(school.pre_gateway_dispatch(event=event))
            old=school._events[school._event_key(self.who)][1]['materials']
            self.assertIsNone(school.pre_gateway_dispatch(event=event))
            self.assertEqual(school._events[school._event_key(self.who)][1]['materials'],old)

    def test_symlink_registration_rejected_but_native_message_preserved(self):
        p=self.root/'target';p.write_bytes(b'synthetic');link=self.root/'screen.png';link.symlink_to(p)
        event=NS(source=NS(user_id=self.who['sender'],chat_id=self.who['chat'],platform=NS(value='lark')),
                 message_id='msg1',text='read',media_urls=[str(link)],internal=False)
        with patch.object(school,'binding',return_value=self.config),patch.object(school,'_native_profile',return_value='school'),patch.object(school,'_material_registry',return_value=self.registry):
            self.assertIsNone(school.pre_gateway_dispatch(event=event))
            self.assertEqual(event.media_urls,[str(link)])
            record=school._events[school._event_key(self.who)][1]
            self.assertNotIn('materials',record)
            self.assertEqual(record['media_error'],'school_media_registration_failed')


class BlobRefFormatTests(unittest.TestCase):
    """Production 2026-10-04: 'school-media:<hex>' failed intake's _safe_ref."""

    def test_ingress_blob_ref_passes_multimodal_intake_safety(self):
        import inspect
        from adapters.multimodal.intake import _safe_ref
        import school_ingress
        source = inspect.getsource(school_ingress._register_media)
        self.assertIn("blob_ref='blob:school-media/'", source)
        self.assertTrue(_safe_ref('blob:school-media/' + 'a' * 64))
        self.assertFalse(_safe_ref('school-media:' + 'a' * 64))
