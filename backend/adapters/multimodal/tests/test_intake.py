import hashlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

from adapters.capability_contracts import CapabilityResult, MaterialRef
from adapters.multimodal.intake import inspect_media, is_safe_fetch_target


class MaterialCase(unittest.TestCase):
    def setUp(self):
        # Fixtures stay in this checkout, never in a private/user directory.
        self.temp = tempfile.TemporaryDirectory(
            dir=Path(__file__).parent, prefix="fixture-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.resolver = Mock(side_effect=lambda ref: self.root / ref.blob_ref)
        self.host = {"blob_root": self.root, "resolve_blob": self.resolver}

    def material(self, content, name="sample.txt", mime="text/plain", blob="blob-1"):
        path = self.root / blob
        path.write_bytes(content)
        return MaterialRef(
            source_ref={"source_id": "synthetic-m1"}, revision="fixture/v1",
            sha256=hashlib.sha256(content).hexdigest(), mime=mime,
            original_name=name, blob_ref=blob,
            fetched_at="2026-10-03T00:00:00Z", locators=(), kind="original")

    def changed(self, ref, **fields):
        payload = ref.to_dict()
        payload.update(fields)
        return MaterialRef.from_dict(payload)

    def archive(self, entries):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, content in entries:
                archive.writestr(name, content)
        return stream.getvalue()


class IntakeTests(MaterialCase):
    def test_f0_opaque_blob_reference_is_consumed_without_treating_it_as_path(self):
        ref = self.changed(self.material(b"native text"), blob_ref="blob:synthetic-file")
        resolver = Mock(return_value=self.root / "blob-1")
        result = inspect_media(ref, host_ctx={**self.host, "resolve_blob": resolver})
        self.assertEqual(result.status, "ok")
        resolver.assert_called_once_with(ref)

    def test_utf16_html_disguised_as_pdf_rejected(self):
        ref = self.material("<html><p>Login</p></html>".encode("utf-16"), "a.pdf", "application/pdf")
        self.assertEqual(inspect_media(ref, host_ctx=self.host).status, "failed")

    def test_zip_duplicate_and_crc_corruption_rejected(self):
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            raw = self.archive([("a.txt", "first"), ("a.txt", "second")])
        result = inspect_media(self.material(raw, "a.zip", "application/zip"), host_ctx=self.host)
        self.assertIn("unsafe_zip_entry", result.gaps)
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w", zipfile.ZIP_STORED) as archive:
            archive.writestr("a.txt", "unique fixture text")
        raw = stream.getvalue().replace(b"unique fixture text", b"UNIQUE fixture text")
        result = inspect_media(self.material(raw, "a.zip", "application/zip"), host_ctx=self.host)
        self.assertIn("invalid_zip", result.gaps)

    def test_invalid_host_limits_missing_file_and_nonregular_file(self):
        ref = self.material(b"native text")
        for limit in (0, -1, True, "8"):
            self.assertEqual(inspect_media(ref, host_ctx={**self.host, "max_file_bytes": limit}).status, "unavailable")
        missing = self.changed(ref, blob_ref="missing")
        self.assertEqual(inspect_media(missing, host_ctx=self.host).status, "failed")
        (self.root / "directory").mkdir()
        self.assertIn("unsafe_blob_path", inspect_media(self.changed(ref, blob_ref="directory"), host_ctx=self.host).gaps)

    def test_signature_overrides_extension_and_preserves_hash(self):
        ref = self.material(b"%PDF-1.4\nsynthetic\n%%EOF\n", "renamed.txt")
        before = (self.root / ref.blob_ref).read_bytes()
        result = inspect_media(ref, host_ctx=self.host)
        self.assertIsInstance(result, CapabilityResult)
        self.assertEqual(result.data["media_type"], "pdf")
        self.assertEqual(result.status, "partial")
        self.assertIn("media_type_mismatch", result.gaps)
        self.assertEqual(result.data["sha256_before"], ref.sha256)
        self.assertEqual(result.data["sha256_after"], ref.sha256)
        self.assertEqual((self.root / ref.blob_ref).read_bytes(), before)
        self.assertNotIn(str(self.root), str(result.to_dict()))

    def test_plain_text_and_default_limit(self):
        ref = self.material("Hello 世界\n".encode())
        result = inspect_media(ref, host_ctx=self.host)
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.data["media_type"], "text")
        self.assertEqual(result.data["max_file_bytes"], 100 * 1024 * 1024)

    def test_html_disguised_as_pdf_rejected(self):
        for content in (b"<!DOCTYPE html><html><body>Login</body></html>",
                        b"<!-- header --><HTML><P>Login</P></HTML>"):
            with self.subTest(content=content):
                ref = self.material(content, "notes.pdf", "application/pdf")
                result = inspect_media(ref, host_ctx=self.host)
                self.assertEqual(result.status, "failed")
                self.assertIn("media_type_mismatch", result.gaps)

    def test_zip_traversal_absolute_windows_and_symlink_rejected(self):
        for name in ("../escape.txt", "/escape.txt", "a/../../escape", "a\\..\\escape",
                     "C:/escape.txt"):
            with self.subTest(name=name):
                ref = self.material(self.archive([(name, "synthetic")]), "x.zip", "application/zip")
                result = inspect_media(ref, host_ctx=self.host)
                self.assertEqual(result.status, "failed")
                self.assertIn("unsafe_zip_entry", result.gaps)
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            info = zipfile.ZipInfo("link")
            info.create_system = 3
            info.external_attr = 0o120777 << 16
            archive.writestr(info, "../outside")
        result = inspect_media(self.material(stream.getvalue(), "x.zip", "application/zip"),
                               host_ctx=self.host)
        self.assertIn("unsafe_zip_entry", result.gaps)

    def test_expanded_zip_limit_and_bad_zip(self):
        ref = self.material(self.archive([("safe.txt", "x" * 1024)]), "x.zip", "application/zip")
        result = inspect_media(ref, host_ctx={**self.host, "max_archive_bytes": 128})
        self.assertEqual(result.status, "failed")
        self.assertIn("archive_too_large", result.gaps)
        ref = self.material(b"PK\x03\x04broken", "x.zip", "application/zip")
        self.assertIn("invalid_zip", inspect_media(ref, host_ctx=self.host).gaps)

    def test_host_file_limit_rejected_before_read(self):
        ref = self.material(b"123456789")
        result = inspect_media(ref, host_ctx={**self.host, "max_file_bytes": 8})
        self.assertEqual(result.status, "failed")
        self.assertIn("file_too_large", result.gaps)
        self.assertEqual(result.data["max_file_bytes"], 8)

    def test_arbitrary_path_input_and_unsafe_blob_do_not_resolve(self):
        ref = self.material(b"safe")
        for value in (str(self.root / "blob-1"), Path(self.root / "blob-1"), ref.to_dict(),
                      self.changed(ref, blob_ref=str(self.root / "blob-1")),
                      self.changed(ref, blob_ref="../blob-1"),
                      self.changed(ref, blob_ref="a/../blob-1"),
                      self.changed(ref, blob_ref="https://example.com/x"),
                      self.changed(ref, blob_ref="C:\\secret")):
            with self.subTest(value=type(value).__name__):
                self.resolver.reset_mock()
                result = inspect_media(value, host_ctx=self.host)
                self.assertEqual(result.status, "failed")
                self.resolver.assert_not_called()

    def test_host_authorization_and_root_are_required(self):
        ref = self.material(b"safe")
        self.assertEqual(inspect_media(ref, host_ctx={"blob_root": self.root}).status, "unavailable")
        denied = Mock(side_effect=PermissionError("PRIVATE-do-not-leak"))
        result = inspect_media(ref, host_ctx={**self.host, "resolve_blob": denied})
        self.assertEqual(result.status, "needs_authorization")
        self.assertNotIn("PRIVATE", str(result.to_dict()))

    def test_outside_root_and_symlink_rejected(self):
        ref = self.material(b"safe")
        outside = {**self.host, "resolve_blob": lambda ref: self.root.parent / "outside"}
        self.assertIn("unsafe_blob_path", inspect_media(ref, host_ctx=outside).gaps)
        (self.root / "link").symlink_to(self.root / "blob-1")
        self.assertIn("unsafe_blob_path", inspect_media(self.changed(ref, blob_ref="link"), host_ctx=self.host).gaps)
        (self.root / "dir-link").symlink_to(self.root, target_is_directory=True)
        self.assertIn("unsafe_blob_path", inspect_media(self.changed(ref, blob_ref="dir-link/blob-1"), host_ctx=self.host).gaps)

    def test_hash_mismatch_and_mutation_fail(self):
        ref = self.material(b"safe text")
        wrong = self.changed(ref, sha256="0" * 64)
        self.assertIn("sha256_mismatch", inspect_media(wrong, host_ctx=self.host).gaps)
        import adapters.multimodal.intake as intake
        original = intake._detect_type

        def mutate(data):
            (self.root / "blob-1").write_bytes(b"evil text")
            return original(data)

        with patch.object(intake, "_detect_type", side_effect=mutate):
            result = inspect_media(ref, host_ctx=self.host)
        self.assertEqual(result.status, "failed")
        self.assertIn("original_changed", result.gaps)

    def test_media_signatures(self):
        cases = [(b"\x89PNG\r\n\x1a\nfixture", "png", "image/png"),
                 (b"RIFF\x00\x00\x00\x00WAVEfixture", "wav", "audio/wav"),
                 (b"\x00\x00\x00\x18ftypisomfixture", "mp4", "video/mp4")]
        for content, kind, mime in cases:
            with self.subTest(kind=kind):
                result = inspect_media(self.material(content, None, mime), host_ctx=self.host)
                self.assertEqual(result.status, "ok")
                self.assertEqual(result.data["media_type"], kind)

    def test_fetch_targets_are_pure_and_reject_nonpublic_addresses(self):
        unsafe = ["http://127.0.0.1/", "http://10.2.3.4/", "http://169.254.169.254/",
                  "http://172.16.0.1/", "http://192.168.1.1/", "http://[::1]/",
                  "http://[fc00::1]/", "http://[fe80::1]/", "http://[::ffff:127.0.0.1]/",
                  "http://localhost/", "http://x.localhost/", "http://2130706433/",
                  "http://127.1/", "http://0177.0.0.1/", "file:///etc/passwd",
                  "https://user:password@example.com/", "http://[", "http://example.com:bad/",
                  "http://example.com/\n", "http://[2001:db8::1]/"]
        with patch("socket.getaddrinfo", side_effect=AssertionError("must not resolve DNS")):
            for url in unsafe:
                with self.subTest(url=url):
                    self.assertFalse(is_safe_fetch_target(url))
            self.assertTrue(is_safe_fetch_target("https://example.com/doc"))
            self.assertTrue(is_safe_fetch_target("https://8.8.8.8/doc"))
