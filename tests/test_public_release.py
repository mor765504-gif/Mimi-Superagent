"""Adversarial tests for the source-side public candidate boundary."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / 'backend' if (ROOT / 'backend').is_dir() else ROOT
TOOL = ROOT / "tools/public_release/export_candidate.py"


def load_tool():
    spec = importlib.util.spec_from_file_location("public_release_candidate", TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CandidateBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(TOOL.exists(), "source-side candidate builder is required")
        self.mod = load_tool()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        # macOS commonly returns /var/... or /tmp, whose parent is a symlink;
        # the exporter intentionally rejects symlinked source ancestors.
        self.base = Path(self.temp.name).resolve()
        self.source = self.base / "source"
        self.source.mkdir()
        self.destination = self.base / "candidate"
        self.report = self.base / "report.json"
        self.revision = "a" * 40
        private = self.source / "backend/deploy/org_sync"
        private.mkdir(parents=True)
        shutil.copyfile(BACKEND / "deploy/org_sync/export.py", private / "export.py")
        shutil.copytree(BACKEND / "deploy/org_sync/templates", private / "templates")
        self.put("backend/core/app.py", "print('example')\n")
        self.put("backend/ops/service.py", "ENABLED = True\n")
        self.put("frontend/server/app.py", "ENABLED = True\n")
        self.put("frontend/index.html", "<!doctype html><title>Example</title>\n")
        for name in self.mod.PUBLIC_GUIDE_FILES:
            self.put(name, "# Guide\n\nPublic example.\n")
        self.put("LICENSE", "All rights reserved.\n")
        self.put("backend/docs/private.md", "DO NOT EXPORT\n")
        self.put("backend/engineering/notes.md", "DO NOT EXPORT\n")
        self.put("backend/tests/evidence/snapshot.json", '{"private":true}\n')
        self.put("backend/AGENTS.md", "DO NOT EXPORT\n")
        self.policy = {"replacements": {}, "source_repository": "source/project"}
        self.save_policy()
        self.rules = types.SimpleNamespace(
            include=lambda name: True,
            transform=lambda name, text: text,
            generated_files=lambda root: {},
            audit_metadata=lambda: {"blockers": []},
        )

    def put(self, name, text):
        path = self.source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def save_policy(self):
        self.put("backend/deploy/org_sync/private-policy.json", json.dumps(self.policy))

    def inventory(self):
        entries = []
        for path in sorted(self.source.rglob("*")):
            if path.is_file() and ".git" not in path.parts:
                data = path.read_bytes()
                sha = hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()
                entries.append({"path": path.relative_to(self.source).as_posix(),
                                "type": "blob", "mode": "100755" if path.stat().st_mode & 0o111 else "100644", "sha": sha})
        return {"sha": self.revision, "tree": entries, "truncated": False,
                "source_main_commit_date": "2020-01-01T00:00:00Z"}

    def build(self, inventory=None, **kwargs):
        return self.mod.build(self.source, self.destination, self.revision,
                              inventory=self.inventory() if inventory is None else inventory,
                              report=self.report, rules=self.rules, **kwargs)

    def assert_blocked(self, code, inventory=None):
        result = self.build(inventory)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertIn(code, result["blockers"])
        self.assertFalse(self.destination.exists())
        self.assertTrue(self.report.is_file())
        self.assertFalse(list(self.base.glob(".public-candidate-*")))

    def test_export_keeps_product_roots_and_excludes_private_controls(self):
        result = self.build()
        self.assertEqual(result["status"], "SEALED_UNAPPROVED")
        self.assertTrue((self.destination / "backend/ops/service.py").is_file())
        self.assertTrue((self.destination / "frontend/server/app.py").is_file())
        for name in ("backend/docs", "backend/engineering", "backend/AGENTS.md",
                     "backend/deploy/org_sync/export.py", "backend/deploy/org_sync/private-policy.json", "backend/tests/evidence", "sources.lock.json"):
            self.assertFalse((self.destination / name).exists(), name)
        self.assertEqual({p.name for p in (self.destination / 'backend/deploy/org_sync/templates').iterdir()},
                         {'card.json', 'profiles.json', 'runtime.yaml'})
        public = b"\n".join(p.read_bytes() for p in self.destination.rglob("*") if p.is_file() and ".git" not in p.parts)
        self.assertNotIn(self.revision.encode(), public)
        self.assertNotIn(b"DO NOT EXPORT", public)

    def test_missing_included_file_is_not_silently_dropped(self):
        inventory = self.inventory()
        (self.source / "backend/ops/service.py").unlink()
        self.assert_blocked("missing_or_nonregular_source", inventory)

    def test_public_guides_are_source_bound_and_unselected_docs_stay_private(self):
        self.put('README.md', '# Guide\n\n[Operations](docs/OPERATIONS.md)\n')
        self.put('docs/secret.md', 'DO NOT EXPORT\n')
        result = self.build()
        self.assertEqual(result['status'], 'SEALED_UNAPPROVED', result)
        self.assertEqual((self.destination/'README.md').read_text(), '# Guide\n\n[Operations](docs/OPERATIONS.md)\n')
        self.assertFalse((self.destination/'docs/secret.md').exists())
        record = result['public_guide_source_map']['README.md']
        self.assertEqual(record['source_sha256'], hashlib.sha256((self.source/'README.md').read_bytes()).hexdigest())
        self.assertEqual(record['output_sha256'], hashlib.sha256((self.destination/'README.md').read_bytes()).hexdigest())

    def test_guide_rejects_missing_links_and_unknown_credentials(self):
        self.put('README.md', '# Guide\n\n[Missing](docs/private.md)\n')
        result = self.build()
        self.assertEqual(result['status'], 'BLOCKED')
        self.assertIn('public_guide_link_unavailable', result['blockers'])
        self.assertEqual(result['guide_findings'][0]['path'], 'README.md')
        self.assertFalse(self.destination.exists())
        self.put('README.md', "# Guide\n\napi_key='sk-" + 'Z'*32 + "'\n")
        self.assert_blocked('credential_signature')

    def test_missing_public_guide_fails_closed(self):
        (self.source/'docs/OPERATIONS.md').unlink()
        self.assert_blocked('public_guide_source_missing')

    def test_guide_links_cover_images_references_html_and_headings(self):
        stage = self.base/'link-stage'; stage.mkdir()
        for name in self.mod.PUBLIC_GUIDE_FILES:
            path=stage/name; path.parent.mkdir(parents=True, exist_ok=True); path.write_text('# Guide\n')
        readme=stage/'README.md'
        readme.write_text('# Guide\n\n![Picture](missing.png)\n[ref]: docs/no.md\n<a href="absent.html">x</a>\n[part](docs/OPERATIONS.md#missing)\n[private](https://example.invalid/source/project)\n[bad](javascript:alert)\n')
        findings=self.mod.guide_link_findings(stage)
        self.assertEqual([x['reason'] for x in findings].count('unavailable_local_target'), 3)
        self.assertIn('unavailable_heading', [x['reason'] for x in findings])
        self.assertIn('private_reference_requires_review', [x['reason'] for x in findings])
        self.assertIn('unsupported_link_scheme', [x['reason'] for x in findings])
        self.assertNotIn('missing.png', json.dumps(findings))

    def test_guide_uses_reviewed_brand_asset_in_export(self):
        name = 'frontend/web/assets/mimi/default.png'
        image = self.source/name
        image.parent.mkdir(parents=True)
        shutil.copyfile(ROOT/name, image)
        self.put('docs/guide/OVERVIEW.en.md', '# Guide\n\n![Mimi](../../frontend/web/assets/mimi/default.png)\n')
        result = self.build()
        self.assertEqual(result['status'], 'SEALED_UNAPPROVED', result)
        self.assertTrue((self.destination/name).is_file())
        self.assertIn(name, result['files'])

    def test_public_context_template_rejects_new_credentials(self):
        template = self.source / 'backend/deploy/org_sync/templates/runtime.yaml'
        template.write_text(template.read_text() + "\napi_key: 'sk-" + 'Z'*32 + "'\n")
        result = self.build()
        self.assertEqual(result['status'], 'BLOCKED')
        self.assertIn('credential_signature', result['blockers'])
        self.assertFalse(self.destination.exists())

    def test_persona_export_keeps_builder_and_uses_only_public_templates(self):
        self.put('backend/deploy/hermes/persona/build.py', '# public builder\n')
        self.put('backend/deploy/hermes/persona/card.json', '{"private_marker": "DO NOT EXPORT"}')
        self.put('backend/deploy/hermes/persona/evals/private.py', '# DO NOT EXPORT\n')
        self.put('backend/deploy/hermes/persona/provenance.json', '{"private": true}')
        result = self.build()
        self.assertEqual(result['status'], 'SEALED_UNAPPROVED', result)
        persona = self.destination/'backend/deploy/hermes/persona'
        templates = self.destination/'backend/deploy/org_sync/templates'
        self.assertTrue((persona/'build.py').is_file())
        for name in ('card.json', 'profiles.json', 'runtime.yaml'):
            self.assertEqual((persona/name).read_bytes(), (templates/name).read_bytes())
        self.assertNotIn(b'DO NOT EXPORT', (persona/'card.json').read_bytes())
        self.assertFalse((persona/'evals').exists())
        self.assertFalse((persona/'provenance.json').exists())

    def test_generated_persona_must_match_reviewed_public_template(self):
        original_load = self.mod.load_module
        def load(path, name):
            module = original_load(path, name)
            if name == '_private_backend_exporter':
                original_export = module.export
                def export(*args, **kwargs):
                    result = original_export(*args, **kwargs)
                    (Path(kwargs['destination'])/'deploy/hermes/persona/card.json').write_text('{}')
                    return result
                module.export = export
            return module
        with patch.object(self.mod, 'load_module', side_effect=load):
            result = self.build()
        self.assertEqual(result['status'], 'BLOCKED')
        self.assertIn('public_persona_template_mismatch', result['blockers'])
        self.assertFalse(self.destination.exists())

    def test_stale_inventory_blob_sha_is_rejected(self):
        inventory = self.inventory()
        self.put("backend/core/app.py", "print('changed')\n")
        self.assert_blocked("source_blob_mismatch", inventory)

    def test_source_executable_mode_is_verified(self):
        inventory = self.inventory()
        (self.source / "backend/core/app.py").chmod(0o755)
        self.assert_blocked("source_mode_mismatch", inventory)

    def test_symlink_in_source_cannot_escape(self):
        inventory = self.inventory()
        path = self.source / "backend/core/app.py"
        path.unlink()
        path.symlink_to(self.put("outside.py", "print('outside')\n"))
        self.assert_blocked("source_symlink", inventory)

    def test_unsafe_excluded_inventory_path_still_blocks(self):
        inventory = self.inventory()
        inventory["tree"].append({"path": "backend/docs/../secret", "type": "blob", "mode": "100644", "sha": "b" * 40})
        self.assert_blocked("unsafe_inventory_path", inventory)

    def test_private_policy_cannot_leak_via_another_product_path(self):
        self.put("backend/core/private-policy.json", '{"source_repository":"private/owner"}\n')
        self.assert_blocked("private_control_file")

    def test_unknown_media_blocks_without_exact_approval(self):
        path = self.source / "frontend/logo.png"
        path.write_bytes(b"\x89PNG\r\n\x1a\nexample")
        self.assert_blocked("unapproved_media")

    def test_copyright_text_is_never_silently_anonymized(self):
        self.put("frontend/vendor/LICENSE", "Copyright Person <person@private.example.org>\n")
        self.policy["replacements"] = {"Person": "Example"}
        self.save_policy()
        self.assert_blocked("attribution_requires_review")

    def test_no_top_level_license_is_reported_without_fabrication(self):
        (self.source / "LICENSE").unlink()
        result = self.build()
        self.assertEqual(result["status"], "SEALED_UNAPPROVED")
        self.assertIn("missing_root_license", result["blockers"])
        self.assertFalse((self.destination / "LICENSE").exists())

    def test_existing_destination_is_never_replaced(self):
        self.destination.mkdir()
        sentinel = self.destination / "keep"
        sentinel.write_text("keep")
        result = self.build()
        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(sentinel.read_text(), "keep")

    def test_report_inside_source_is_rejected_without_writes(self):
        self.report = self.source / "report.json"
        result = self.build()
        self.assertEqual(result["status"], "BLOCKED")
        self.assertFalse(self.report.exists())

    def test_truncated_inventory_is_refused(self):
        inventory = self.inventory()
        inventory["truncated"] = True
        self.assert_blocked("invalid_or_incomplete_inventory", inventory)

    def test_generated_license_cannot_overwrite_real_attribution(self):
        self.put("frontend/LICENSE", "Copyright Original Author\n")
        self.rules.generated_files = lambda root: {"LICENSE": "Copyright Example\n"}
        self.assert_blocked("attribution_requires_review")

    def test_provenance_removed_but_third_party_commit_pin_retained(self):
        self.policy["source_repository"] = "private-owner/private-repo"
        self.save_policy()
        self.put("backend/core/links.py", "SOURCE = 'https://github.com/private-owner/private-repo/tree/" + self.revision + "'\nTHIRD_PARTY = 'https://github.com/example/vendor/tree/" + "b" * 40 + "'\n")
        result = self.build()
        self.assertEqual(result["status"], "SEALED_UNAPPROVED")
        text = (self.destination / "backend/core/links.py").read_text()
        self.assertNotIn("private-owner", text)
        self.assertNotIn(self.revision, text)
        self.assertIn("https://github.com/example/vendor/tree/" + "b" * 40, text)

    def test_first_party_url_tail_is_removed_without_touching_third_party_pin(self):
        self.policy["source_repository"] = "private-owner/private-repo"
        self.save_policy()
        historical = "c" * 40
        private_url = "https://github.com/private-owner/private-repo/blob/" + historical + "/internal/path.py"
        raw_url = "https://raw.githubusercontent.com/private-owner/private-repo/" + historical + "/internal/path.py"
        third_party = "https://github.com/example/vendor/blob/" + historical + "/public/path.py"
        self.put("backend/core/links.py", "LINKS = " + repr(private_url + "). " + raw_url + ", git@github.com:private-owner/private-repo.git; " + third_party) + "\n")
        result = self.build()
        self.assertEqual(result["status"], "SEALED_UNAPPROVED")
        text = (self.destination / "backend/core/links.py").read_text()
        self.assertNotIn("private-owner", text)
        self.assertNotIn("internal/path.py", text)
        self.assertEqual(text.count(historical), 1)
        self.assertIn(third_party, text)
        self.assertIn("https://example.invalid/source/project).", text)
        self.assertIn("https://example.invalid/source/project,", text)
        self.assertIn("https://example.invalid/source/project;", text)

    def test_third_party_url_pin_equal_to_source_revision_is_unchanged(self):
        url = "https://github.com/example/vendor/tree/" + self.revision
        self.put("backend/core/links.py", "URL = " + repr(url) + "\n")
        result = self.build()
        self.assertEqual(result["status"], "SEALED_UNAPPROVED")
        self.assertIn(url, (self.destination / "backend/core/links.py").read_text())

    def test_retained_exact_binary_approval_still_needs_media_review(self):
        name = "frontend/logo.png"
        payload = b"\x89PNG\r\n\x1a\nexample"
        (self.source / name).write_bytes(payload)
        self.policy["approved_media_sha256"] = {name: hashlib.sha256(payload).hexdigest()}
        self.save_policy()
        result = self.build()
        self.assertEqual(result["status"], "SEALED_UNAPPROVED")
        self.assertEqual((self.destination / name).read_bytes(), payload)
        self.assertIn("binary_media_review_required", result["blockers"])
        self.assertIn("documentation_semantic_review_required", result["blockers"])

    def test_unused_binary_approval_does_not_claim_media_was_retained(self):
        self.policy["approved_media_sha256"] = {"frontend/absent.png": "d" * 64}
        self.save_policy()
        result = self.build()
        self.assertEqual(result["status"], "SEALED_UNAPPROVED")
        self.assertNotIn("binary_media_review_required", result["blockers"])
        self.assertIn("documentation_semantic_review_required", result["blockers"])

    def test_source_files_are_unchanged_by_import_and_build(self):
        before = {p.relative_to(self.source): p.read_bytes() for p in self.source.rglob("*") if p.is_file()}
        result = self.build()
        self.assertEqual(result["status"], "SEALED_UNAPPROVED")
        after = {p.relative_to(self.source): p.read_bytes() for p in self.source.rglob("*") if p.is_file()}
        self.assertEqual(before, after)

    def test_json_escaped_private_value_cannot_bypass_scan(self):
        self.policy["forbidden_values"] = ["PrivateExample"]
        self.save_policy()
        self.put("backend/core/data.json", '{"name":"\\u0050rivateExample"}\n')
        self.assert_blocked("decoded_privacy_scan_failed")

    def test_javascript_hex_escaped_token_cannot_bypass_scan(self):
        self.put("frontend/token.js", "const token = '\\x67hp_" + "Q" * 30 + "';\n")
        self.assert_blocked("credential_signature")

    def test_percent_encoded_private_value_cannot_bypass_scan(self):
        self.policy["forbidden_values"] = ["PrivateExample"]
        self.save_policy()
        self.put("backend/core/data.json", '{"url":"https://example.com/%2550rivateExample"}\n')
        self.assert_blocked("decoded_privacy_scan_failed")

    def test_excessive_encoding_depth_fails_closed(self):
        self.put("frontend/token.js", "const encoded = '%252525252525252525252541';\n")
        self.assert_blocked("encoded_text_depth_exceeded")

    def test_html_entities_cannot_hide_known_private_value(self):
        self.policy["forbidden_values"] = ["PrivateExample"]
        self.save_policy()
        self.put("frontend/example.html", "<p>" + "".join("&#" + str(ord(c)) + ";" for c in "PrivateExample") + "</p>\n")
        self.assert_blocked("decoded_privacy_scan_failed")

    def test_explicit_base64_decoder_cannot_hide_a_token(self):
        import base64
        payload = base64.b64encode(("ghp_" + "Q" * 30).encode()).decode()
        self.put("frontend/token.js", "const token = atob('" + payload + "');\n")
        self.assert_blocked("credential_signature")

    def test_percent_decode_preserves_url_structure_and_inspects_components(self):
        views = self.mod.decoded_views("hysteria2://example%2Fcredential@host.example:443/")
        self.assertIn("example/credential", views)
        self.assertNotIn("hysteria2://example/credential@host.example:443/", views)

    def test_report_directory_cannot_leave_an_unreported_candidate(self):
        self.report.mkdir()
        result = self.build()
        self.assertEqual(result["status"], "BLOCKED")
        self.assertFalse(self.destination.exists())

    def test_backend_producer_sibling_residue_stays_outside_candidate(self):
        original_load = self.mod.load_module
        def load(path, name):
            module = original_load(path, name)
            if name == "_private_backend_exporter":
                original_export = module.export
                def export(*args, **kwargs):
                    result = original_export(*args, **kwargs)
                    residue = Path(kwargs["destination"]).parent / ".org-sync-leftover"
                    residue.mkdir()
                    (residue / ".org-sync-manifest.json").write_text(json.dumps({"source_sha": self.revision}))
                    return result
                module.export = export
            return module
        with patch.object(self.mod, "load_module", side_effect=load):
            result = self.build()
        self.assertEqual(result["status"], "SEALED_UNAPPROVED")
        self.assertTrue((self.destination / "backend/core/app.py").is_file())
        self.assertFalse(list(self.destination.rglob(".org-sync-leftover")))
        self.assertFalse(list(self.base.glob(".public-isolation-*")))

    def test_normal_checkout_requires_clean_tracked_files(self):
        def git(*args):
            return subprocess.check_output(["git", "-C", str(self.source), *args], text=True).strip()
        git("init", "--quiet")
        git("add", "--all")
        git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false", "commit", "-qm", "fixture")
        revision = git("rev-parse", "HEAD")
        self.put("backend/core/app.py", "print('dirty')\n")
        result = self.mod.build(self.source, self.destination, revision, report=self.report, rules=self.rules)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertIn("authenticated_inventory_required", result["blockers"])
        self.assertFalse(self.destination.exists())
        with self.assertRaises(self.mod.Blocked) as blocked:
            self.mod.checkout_inventory(self.source, revision, self.mod.isolated_env(self.base))
        self.assertEqual(blocked.exception.category, "source_tracked_changes")

    def test_git_replace_cannot_substitute_declared_revision(self):
        def git(*args):
            return subprocess.check_output(["git", "-C", str(self.source), *args], text=True).strip()
        git("init", "--quiet")
        git("config", "user.name", "Fixture")
        git("config", "user.email", "fixture@example.invalid")
        git("config", "commit.gpgsign", "false")
        git("add", "--all")
        git("commit", "-qm", "original")
        original = git("rev-parse", "HEAD")
        self.put("backend/core/app.py", "print('replacement')\n")
        git("add", "--all")
        git("commit", "-qm", "replacement")
        replacement = git("rev-parse", "HEAD")
        git("replace", original, replacement)
        git("reset", "--hard", original)
        result = self.mod.build(self.source, self.destination, original, report=self.report, rules=self.rules)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertIn("authenticated_inventory_required", result["blockers"])
        self.assertFalse(self.destination.exists())
        with self.assertRaises(self.mod.Blocked) as blocked:
            self.mod.checkout_inventory(self.source, original, self.mod.isolated_env(self.base))
        self.assertEqual(blocked.exception.category, "source_replace_objects")

    def test_fresh_git_ignores_ambient_hooks_identity_and_object_directory(self):
        # Demonstrate why rev-list alone cannot establish that build created a
        # repository: Git can discover a repository above the candidate.
        clean_env = self.mod.isolated_env(self.base)
        subprocess.run(["git", "-C", str(self.base), "init", "--quiet"],
                       env=clean_env, check=True)
        victim = self.base / "victim"
        victim.mkdir()
        hooks = self.base / "hooks"
        hooks.mkdir()
        hook = hooks / "pre-commit"
        hook.write_text("#!/bin/sh\ntouch '" + str(self.base / "hook-fired") + "'\nexit 1\n")
        hook.chmod(0o755)
        config = self.base / "ambient.gitconfig"
        config.write_text('[core]\n hooksPath = ' + str(hooks) + '\n[user]\n name = Private Name\n email = private@private.invalid\n[commit]\n gpgsign = true\n')
        with patch.dict(os.environ, {"GIT_DIR": str(victim), "GIT_OBJECT_DIRECTORY": str(victim),
                                    "GIT_CONFIG_GLOBAL": str(config), "GIT_AUTHOR_NAME": "Private Name",
                                    "GIT_AUTHOR_EMAIL": "private@private.invalid"}):
            with patch.object(self.mod, "git_run", side_effect=AssertionError("build must not invoke Git")):
                result = self.build()
            self.assertEqual(result["status"], "SEALED_UNAPPROVED")
            self.assertFalse((self.destination / ".git").exists())
            self.assertFalse(result["git"]["created"])
            discovered = subprocess.check_output(
                ["git", "-C", str(self.destination), "rev-parse", "--show-toplevel"],
                env=clean_env, text=True).strip()
            self.assertEqual(Path(discovered).resolve(), self.base)
            # Exercise the isolated Git constructor explicitly in this disposable
            # fixture; build() itself must never create or discover a repository.
            isolation = self.base / "git-isolation"
            isolation.mkdir()
            self.mod.init_isolated_git(self.destination, result["files"], isolation)
            discovered = subprocess.check_output(
                ["git", "-C", str(self.destination), "rev-parse", "--show-toplevel"],
                env=clean_env, text=True).strip()
            self.assertEqual(Path(discovered).resolve(), self.destination)
        self.assertEqual(result["status"], "SEALED_UNAPPROVED")
        self.assertFalse((self.base / "hook-fired").exists())
        self.assertEqual(list(victim.iterdir()), [])
        def git(*args):
            return subprocess.check_output(["git", "-C", str(self.destination), *args], text=True).strip()
        self.assertEqual(git("rev-list", "--count", "HEAD"), "1")
        self.assertEqual(git("remote"), "")
        self.assertEqual(git("show", "-s", "--format=%ae"), "noreply@invalid")
        self.assertNotIn("Private Name", git("show", "-s", "--format=fuller"))
        self.assertFalse((self.destination / ".git/objects/info/alternates").exists())
        self.assertFalse((self.destination / ".git/logs").exists())




class ReviewedOnboardingLiteralTests(unittest.TestCase):
    def test_only_exact_reviewed_assignment_in_its_source_file_is_accepted(self):
        builder = load_tool()
        exporter = builder.load_module(BACKEND / 'deploy/org_sync/export.py', '_onboarding_privacy')
        policy = json.loads((BACKEND / 'deploy/org_sync/private-policy.json').read_text())
        name = 'deploy/mimi_cli/tests/test_mimi_harness_onboarding.py'
        literals = policy['reviewed_synthetic_literals'][name]
        self.assertEqual(len(literals), 1)
        literal = literals[0]
        self.assertEqual(hashlib.sha256(literal.encode()).hexdigest(),
                         '8f2dacac153dd625dad4727c36bb072bc533bc193dc0c708bff315daf5b573a1')
        privacy = exporter.Privacy(policy)
        builder.raw_credentials(literal, name, privacy, exporter)
        privacy.scan(literal, name)
        for unreviewed in (literal.replace('explicit', 'unreviewed-784239'),
                           literal + "\napi_key='unreviewed-784239'",
                           literal + "\napi_key='sk-" + 'Z' * 32 + "'"):
            with self.subTest(digest=hashlib.sha256(unreviewed.encode()).hexdigest()):
                with self.assertRaises(builder.Blocked):
                    builder.raw_credentials(unreviewed, name, privacy, exporter)
                with self.assertRaises(exporter.Refusal):
                    privacy.scan(unreviewed, name)
        with self.assertRaises(builder.Blocked):
            builder.raw_credentials(literal, 'deploy/mimi_cli/tests/other.py', privacy, exporter)
        with self.assertRaises(exporter.Refusal):
            privacy.scan(literal, 'deploy/mimi_cli/tests/other.py')


class CanonicalBoundaryTests(unittest.TestCase):
    save_policy = CandidateBoundaryTests.save_policy
    setUp = CandidateBoundaryTests.setUp
    put = CandidateBoundaryTests.put
    inventory = CandidateBoundaryTests.inventory

    def canonicalize(self):
        for name in self.mod.PUBLIC_GUIDE_FILES:
            original = self.source / name
            target = self.source / 'tools/public_release/guides' / name
            target.parent.mkdir(parents=True, exist_ok=True)
            original.rename(target)
        shutil.rmtree(self.source / 'docs')
        backend = self.source / 'backend'
        for path in backend.iterdir():
            path.rename(self.source / path.name)
        backend.rmdir()
        self.put('sources.lock.json', json.dumps({'canonical': {
            'repository': 'example/canonical', 'layout': 'canonical',
            'path_mapping': {'backend': '.', 'frontend': 'frontend', 'mac': 'mac'}}}))
        self.put('incoming/private.txt', 'DO NOT EXPORT')
        self.put('research/private.txt', 'DO NOT EXPORT')
        self.put('materials/private.txt', 'DO NOT EXPORT')
        self.put('core/__main__.py', "print('canonical-cli-executed')\n")

    def build(self, inventory=None):
        return self.mod.build(self.source, self.destination, self.revision,
            inventory=self.inventory() if inventory is None else inventory,
            report=self.report, rules=self.rules, layout='canonical')

    def test_mapping_and_actual_artifact_cli_outside_checkout(self):
        self.canonicalize()
        result = self.build()
        self.assertEqual(result['status'], 'SEALED_UNAPPROVED', result)
        self.assertEqual(result['release_source_provenance']['source_sha'], self.revision)
        mapping = result['release_source_provenance']['source_paths']
        self.assertEqual(mapping['backend/core/app.py'], 'core/app.py')
        self.assertEqual(mapping['README.md'], 'tools/public_release/guides/README.md')
        self.assertFalse((self.destination / 'incoming').exists())
        self.assertFalse((self.destination / 'research').exists())
        self.assertFalse((self.destination / 'materials').exists())
        self.assertFalse((self.destination / 'sources.lock.json').exists())
        result = subprocess.run([sys.executable, '-I', '-B', '-c',
            'import runpy,sys;sys.path.insert(0,sys.argv[1]);runpy.run_module("core",run_name="__main__")',
            str(self.destination / 'backend')], cwd=self.base, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), 'canonical-cli-executed')

    def test_current_release_wrapper_preserves_strict_marker_validation(self):
        self.canonicalize()
        self.put('tools/superagent.py', (ROOT / 'tools/superagent.py').read_text())
        result = self.build()
        self.assertEqual(result['status'], 'SEALED_UNAPPROVED', result)
        text = (self.destination / 'tools/superagent.py').read_text()
        self.assertIn('Missing source lock or validated release-layout.json', text)
        self.assertEqual(json.loads((self.destination / 'release-layout.json').read_text())[
            'path_mapping']['backend'], 'backend')
        result = subprocess.run([sys.executable, '-B',
            str(self.destination / 'tools/superagent.py'), 'sources'],
            cwd=self.base, capture_output=True, text=True)
        # This deliberately tiny fixture lacks the real core package marker.
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Missing paired source', result.stderr)

    def test_inherited_license_maps_byte_identically(self):
        self.canonicalize()
        original = (self.source / 'LICENSE').read_bytes()
        (self.source / 'LICENSE').unlink()
        target = self.source / 'tools/public_release/guides/LICENSE'
        target.write_bytes(original)
        result = self.build()
        self.assertEqual(result['status'], 'SEALED_UNAPPROVED', result)
        self.assertEqual((self.destination / 'LICENSE').read_bytes(), original)
        self.assertEqual(result['release_source_provenance']['source_paths']['LICENSE'],
                         'tools/public_release/guides/LICENSE')

    def test_duplicate_backend_is_blocked(self):
        self.canonicalize()
        self.put('backend/core/duplicate.py', '# duplicate')
        self.assertIn('duplicate_backend_source', self.build()['blockers'])
        self.assertFalse(self.destination.exists())

    def test_missing_source_and_symlink_are_blocked(self):
        self.canonicalize()
        inventory = self.inventory()
        source = self.source / 'core/app.py'
        source.unlink()
        self.assertIn('source_verification_failed', self.build(inventory)['blockers'])
        source.symlink_to(self.source / 'ops/service.py')
        self.assertIn('source_verification_failed', self.build(inventory)['blockers'])
        self.assertFalse(self.destination.exists())

    def test_missing_marker_and_duplicate_inventory_are_blocked(self):
        self.canonicalize()
        self.put('sources.lock.json', '{}')
        self.assertIn('canonical_layout_marker_invalid', self.build()['blockers'])
        inventory = self.inventory()
        inventory['tree'].append(inventory['tree'][0])
        self.assertIn('duplicate_inventory_path', self.build(inventory)['blockers'])

    def test_privacy_policy_remains_active_on_canonical_sources(self):
        self.canonicalize()
        self.put('core/secret.py', "api_key='sk-" + 'Q' * 32 + "'\n")
        result = self.build()
        self.assertEqual(result['status'], 'BLOCKED')
        self.assertIn('credential_signature', result['blockers'])
        self.assertFalse(self.destination.exists())


if __name__ == "__main__":
    unittest.main()
