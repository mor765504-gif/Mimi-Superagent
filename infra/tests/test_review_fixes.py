"""P1 path aliases and P2 real cryptographic validation, without live resources."""
import base64
import json
import os
from pathlib import Path
import subprocess
import unittest

from infra_validation import EXTENSIONS
from test_maintenance import OfflineCase, SCRIPTS, dummy_cred
from test_safety import module
from synthetic_reality import synthetic_pair


class InstallRootTests(OfflineCase):
    def test_root_aliases_rejected_before_any_write_command(self):
        alias = self.base / 'root-alias'
        alias.symlink_to('/', target_is_directory=True)
        guard = self.base / 'install-guard.sh'
        # BASH_ENV overrides the first and every subsequent installer command.
        # Baseline aborts at install's return 97, BEFORE mkdir or redirection.
        # This never executes install against a real root destination.
        guard.write_text('install() { echo blocked >&2; return 97; }\n'
                         'chmod() { echo blocked >&2; return 97; }\n'
                         'systemctl() { echo blocked >&2; return 97; }\n')
        for destination in ('/', '//', '/usr/..', str(alias), str(alias) + '/usr/..'):
            with self.subTest(destination=destination):
                result = subprocess.run(['bash', str(SCRIPTS / 'install.sh'), '--destdir', destination],
                                        env=dict(self.env, BASH_ENV=str(guard)), capture_output=True, text=True)
                self.assertEqual(result.returncode, 2, 'root aliases must fail during argument validation')
                self.assertNotIn('blocked', result.stderr, 'reached a write command before root rejection')

    def test_missing_crypto_dependency_blocks_install_before_writes(self):
        fake = self.bin / 'openssl'
        fake.write_text('#!/bin/sh\nexit 1\n')
        fake.chmod(0o755)
        root = self.base / 'not-created'
        result = subprocess.run(['bash', str(SCRIPTS / 'install.sh'), '--destdir', str(root)],
                                env=self.env, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(root.exists())


class RealityValidationTests(OfflineCase):
    def test_malformed_key_and_sid_cannot_render(self):
        subs = module('subs')
        from test_maintenance import dummy_config
        encode = lambda raw: base64.urlsafe_b64encode(raw).decode().rstrip('=')
        cases = [('private_key', 'not-a-real-key'), ('public_key', 'not-a-real-key'),
                 ('private_key', encode(bytes(31))), ('public_key', encode(bytes(33))),
                 ('private_key', '+' * 43), ('public_key', '/' * 43),
                 ('short_id', 'a'), ('short_id', '0123456789abcdef01'),
                 ('short_id', 'zz'), ('short_id', '12 34')]
        for field, value in cases:
            with self.subTest(field=field, case=cases.index((field, value))):
                cred = dummy_cred()
                cred['reality'][field] = value
                with self.assertRaises(ValueError):
                    subs.render(cred, dummy_config())

    def test_wrong_key_pair_cannot_render(self):
        subs = module('subs')
        from test_maintenance import dummy_config
        cred = dummy_cred()
        cred['reality']['public_key'] = synthetic_pair('different identity')[1]
        with self.assertRaises(ValueError):
            subs.render(cred, dummy_config())

    def test_real_openssl_accepts_matched_runtime_pair(self):
        # No OpenSSL mock: both derivation and production validation are native.
        validation = module('infra_validation')
        cred = dummy_cred()
        self.assertEqual(len(validation.credentials(cred)), 2)

    def test_invalid_pair_preserves_entire_published_directory(self):
        self.assertEqual(self.generate_subs().returncode, 0)
        before = {p.name: p.read_bytes() for p in self.subs.iterdir()}
        self.assertEqual(len(before), 2 * len(EXTENSIONS))
        cred = dummy_cred()
        cred['reality']['public_key'] = synthetic_pair('different identity')[1]
        self.cred.write_text(json.dumps(cred))
        result = self.generate_subs()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual({p.name: p.read_bytes() for p in self.subs.iterdir()}, before)
        self.assertNotIn(cred['reality']['private_key'], result.stdout + result.stderr)
        self.assertNotIn(cred['reality']['public_key'], result.stdout + result.stderr)

    def test_bad_keys_keep_existing_config(self):
        before = self.cfg.read_bytes()
        cred = dummy_cred()
        cred['reality']['private_key'] = 'not-a-real-key'
        self.cred.write_text(json.dumps(cred))
        self.assertNotEqual(self.build().returncode, 0)
        self.assertEqual(self.cfg.read_bytes(), before)

    def test_unsupported_crypto_backend_keeps_old_subscriptions_and_hides_diagnostics(self):
        self.assertEqual(self.generate_subs().returncode, 0)
        before = {p.name: p.read_bytes() for p in self.subs.iterdir()}
        fake = self.bin / 'openssl'
        fake.write_text('#!/bin/sh\necho DUMMY_BACKEND_SECRET >&2\nexit 1\n')
        fake.chmod(0o755)
        result = self.generate_subs()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual({p.name: p.read_bytes() for p in self.subs.iterdir()}, before)
        self.assertNotIn('DUMMY_BACKEND_SECRET', result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
