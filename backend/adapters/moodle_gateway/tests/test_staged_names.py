"""Real Node staging -> Python adoption/ZIP, with synthetic bytes and host only."""
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import zipfile

from adapters.capability_contracts import MaterialRef
from adapters.moodle_gateway import contract, ports
from adapters.moodle_gateway.packager import OriginalPackager
from .fakes import bundle


class StagedNamesTests(unittest.TestCase):
    def test_node_names_are_accepted_by_python_and_original_names_survive_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            root.chmod(0o700)
            repo = Path(__file__).resolve().parents[3]
            driver = repo/'attendance/moodle/gateway/tests/fake_staged_names.mjs'
            run = subprocess.run(['node', str(driver), str(root)], cwd=repo,
                env={'PATH':os.environ['PATH']}, text=True, capture_output=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stderr)
            rows = json.loads(run.stdout)
            self.assertEqual(len(rows), 13)
            calls = []

            class Host:
                def service(self, domain, operation, args):
                    calls.append((domain, operation, args))
                    data = (root/args['staged_name']).read_bytes()
                    sha = hashlib.sha256(data).hexdigest()
                    return dict(blob_ref=sha, sha256=sha, bytes=len(data),
                                media_type=args['declared_mime'])

            port = ports.CorePort(None, host_client=Host(),
                host_ctx=dict(owner_ref='synthetic-owner', account_ref='synthetic-account',
                              site_ref='synthetic-site'),
                environ={'ASSISTHUB_MATERIAL_STAGING_DIR':str(root)})
            package_bundle = bundle()
            data_by_sha = {}
            originals = []
            for row in rows:
                with self.subTest(name=row['name']):
                    ev = row['evidence']
                    self.assertIn('blob_ref', ev, ev)
                    staged = ev['blob_ref'].rsplit('/', 1)[-1]
                    data = base64.b64decode(row['content'])
                    self.assertEqual(port.adopt_original(ev['blob_ref'], media_type=ev['mime'],
                        sha256=ev['sha256'], size=len(data)),
                        dict(sha256=ev['sha256'], media_type=ev['mime'], bytes=len(data)))
                    self.assertIsNotNone(ports._NAME.fullmatch(staged), staged)
                    self.assertNotIn('..', staged)
                    material = contract.to_material_ref(ev)
                    self.assertIsInstance(material, MaterialRef)
                    self.assertEqual(material.original_name, row['name'])
                    # Existing ZIP policy caps originals at 200 characters;
                    # the 240-character cases still exercise real adoption.
                    if material.kind == 'original' and len(row['name']) <= 200:
                        package_bundle['evidence_refs'].append(ev)
                        data_by_sha[material.sha256] = data
                        originals.append(row['name'])
            self.assertEqual(len(calls), len(rows))
            self.assertTrue(all(c[:2] == ('materials', 'adopt_original') for c in calls))
            package = OriginalPackager(lambda m:data_by_sha[m.sha256]).build(package_bundle, root)
            with zipfile.ZipFile(root/('package-'+package['sha256']+'.zip')) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                expected = [f'originals/{i}-{name}' for i,name in enumerate(originals, 1)]
                self.assertEqual([f['path'] for f in manifest['files']], expected)
                for item in manifest['files']:
                    self.assertEqual(archive.read(item['path']), data_by_sha[item['sha256']])
                derived = json.loads(archive.read('derived/bundle.json'))
                self.assertEqual([ev['original_name'] for ev in derived['evidence_refs']], originals)
