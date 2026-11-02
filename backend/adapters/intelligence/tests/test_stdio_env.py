import os
from pathlib import Path
import tempfile
import unittest

from adapters.intelligence.stdio_env import load_luna_env, export_luna_env


class LunaEnvFileTests(unittest.TestCase):
    def write_env(self, root, body):
        path = Path(root) / 'mcp-luna.env'
        path.write_text(body)
        path.chmod(0o640)
        return path

    def test_loads_only_explicit_openrouter_credentials(self):
        with tempfile.TemporaryDirectory() as root:
            path = self.write_env(root, 'LUNA_PROVIDER=openrouter\nLUNA_MODEL=fixture/model\n'
                                       'OPENROUTER_API_KEY=fake-value\n')
            loaded = load_luna_env(path, inherited={'OPENROUTER_API_KEY': 'ambient', 'PATH': '/bin'})
        self.assertEqual('fake-value', loaded['OPENROUTER_API_KEY'])
        self.assertNotIn('PATH', loaded)
        self.assertNotIn('ambient', repr(loaded))

    def test_accepts_only_selected_azure_provider_variables(self):
        with tempfile.TemporaryDirectory() as root:
            path = self.write_env(root, 'LUNA_PROVIDER=azure\nLUNA_MODEL=deployment\n'
                                       'AZURE_OPENAI_ENDPOINT=https://example.openai.azure.com/openai/v1\n'
                                       'AZURE_OPENAI_API_KEY=fake-value\n')
            loaded = load_luna_env(path, inherited={})
        self.assertEqual('azure', loaded['LUNA_PROVIDER'])
        self.assertNotIn('OPENROUTER_API_KEY', loaded)

    def test_missing_required_variables_names_the_missing_variable_not_values(self):
        with tempfile.TemporaryDirectory() as root:
            path = self.write_env(root, 'LUNA_PROVIDER=openrouter\nOPENROUTER_API_KEY=do-not-print\n')
            with self.assertRaisesRegex(RuntimeError, 'LUNA_MODEL') as caught:
                load_luna_env(path, inherited={})
        self.assertNotIn('do-not-print', str(caught.exception))

    def test_rejects_unknown_keys_and_group_or_world_writable_file(self):
        with tempfile.TemporaryDirectory() as root:
            path = self.write_env(root, 'LUNA_PROVIDER=openrouter\nLUNA_MODEL=x\n'
                                       'OPENROUTER_API_KEY=x\nUNRELATED_SECRET=x\n')
            with self.assertRaisesRegex(RuntimeError, 'unsupported variable'):
                load_luna_env(path, inherited={})
            path.chmod(0o666)
            with self.assertRaisesRegex(RuntimeError, 'unsafe permissions'):
                load_luna_env(path, inherited={})

    def test_does_not_fall_back_to_ambient_credentials(self):
        with tempfile.TemporaryDirectory() as root:
            path = self.write_env(root, 'LUNA_PROVIDER=openrouter\nLUNA_MODEL=x\n')
            with self.assertRaisesRegex(RuntimeError, 'OPENROUTER_API_KEY'):
                load_luna_env(path, inherited={'OPENROUTER_API_KEY': 'ambient-secret'})

    def test_rejects_world_readable_files_and_symlinks(self):
        with tempfile.TemporaryDirectory() as root:
            path = self.write_env(root, 'LUNA_PROVIDER=openrouter\nLUNA_MODEL=x\nOPENROUTER_API_KEY=x\n')
            for mode in (0o644, 0o604, 0o660, 0o646, 0o641):
                path.chmod(mode)
                with self.assertRaisesRegex(RuntimeError, 'unsafe permissions'):
                    load_luna_env(path)
            path.chmod(0o640)
            link = Path(root) / 'link'
            link.symlink_to(path)
            with self.assertRaisesRegex(RuntimeError, 'unreadable env file'):
                load_luna_env(link)

    def test_rejects_inactive_provider_keys_in_dedicated_file(self):
        with tempfile.TemporaryDirectory() as root:
            path = self.write_env(root, 'LUNA_PROVIDER=openrouter\nLUNA_MODEL=x\nOPENROUTER_API_KEY=x\n'
                                       'AZURE_OPENAI_API_KEY=must-not-pass\n')
            with self.assertRaisesRegex(RuntimeError, 'unsupported variable') as caught:
                load_luna_env(path)
            self.assertNotIn('must-not-pass', str(caught.exception))

    def test_root_export_filters_extra_and_inactive_keys_without_changing_source(self):
        with tempfile.TemporaryDirectory() as root:
            source = self.write_env(root, 'LUNA_PROVIDER=azure\nLUNA_MODEL=deployment\n'
                'AZURE_OPENAI_ENDPOINT=https://example.openai.azure.com/openai/v1\n'
                'AZURE_OPENAI_API_KEY="synthetic-value"\nOPENROUTER_API_KEY=unused\n'
                'CORE_SECRET=unused\n')
            source.chmod(0o600)
            before = source.read_bytes()
            target = Path(root) / 'dedicated.env'
            export_luna_env(source, target)
            self.assertEqual(before, source.read_bytes())
            self.assertEqual(0o600, source.stat().st_mode & 0o777)
            self.assertEqual(0o600, target.stat().st_mode & 0o777)
            loaded = load_luna_env(target)
            self.assertEqual({'LUNA_PROVIDER', 'LUNA_MODEL', 'AZURE_OPENAI_ENDPOINT', 'AZURE_OPENAI_API_KEY'}, set(loaded))
            self.assertEqual('synthetic-value', loaded['AZURE_OPENAI_API_KEY'])

    def test_root_export_uses_existing_openrouter_default_when_provider_is_absent(self):
        with tempfile.TemporaryDirectory() as root:
            source = self.write_env(root, 'LUNA_MODEL=fixture/model\nOPENROUTER_API_KEY=synthetic-key\n')
            source.chmod(0o600)
            target = Path(root) / 'dedicated.env'
            export_luna_env(source, target)
            self.assertEqual('openrouter', load_luna_env(target)['LUNA_PROVIDER'])
            self.assertNotIn('LUNA_PROVIDER', source.read_text())

    def test_dedicated_file_requires_explicit_provider(self):
        with tempfile.TemporaryDirectory() as root:
            path = self.write_env(root, 'LUNA_MODEL=fixture/model\nOPENROUTER_API_KEY=synthetic-key\n')
            with self.assertRaisesRegex(RuntimeError, 'LUNA_PROVIDER'):
                load_luna_env(path)

    def test_export_refuses_existing_target_and_does_not_execute_values(self):
        with tempfile.TemporaryDirectory() as root:
            sentinel = Path(root) / 'must-not-exist'
            source = self.write_env(root, 'LUNA_PROVIDER=openrouter\nLUNA_MODEL=x\n'
                f'OPENROUTER_API_KEY=$(touch {sentinel})\n')
            target = Path(root) / 'dedicated.env'
            export_luna_env(source, target)
            self.assertFalse(sentinel.exists())
            self.assertEqual(f'$(touch {sentinel})', load_luna_env(target)['OPENROUTER_API_KEY'])
            with self.assertRaisesRegex(RuntimeError, 'output already exists'):
                export_luna_env(source, target)

    def test_rejects_duplicates_malformed_files_and_invalid_provider_config(self):
        with tempfile.TemporaryDirectory() as root:
            for body in ('LUNA_PROVIDER=other\n',
                         'LUNA_PROVIDER=openrouter\nLUNA_MODEL=x\nLUNA_MODEL=y\nOPENROUTER_API_KEY=x\n',
                         'LUNA_PROVIDER=openrouter\nLUNA_MODEL=openrouter/auto\nOPENROUTER_API_KEY=x\n',
                         'not an assignment\n',
                         'LUNA_PROVIDER=azure\nLUNA_MODEL=x\nAZURE_OPENAI_ENDPOINT=http://invalid\nAZURE_OPENAI_API_KEY=x\n'):
                path = self.write_env(root, body)
                with self.assertRaises(RuntimeError):
                    load_luna_env(path)


if __name__ == '__main__':
    unittest.main()
