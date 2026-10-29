import importlib.util
import pathlib
import subprocess
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('route', pathlib.Path(__file__).with_name('ci_doc_route.py'))
route = importlib.util.module_from_spec(spec); spec.loader.exec_module(route)

class RoutingTests(unittest.TestCase):
    def test_real_git_diffs(self):
        with tempfile.TemporaryDirectory() as d:
            def git(*args): return subprocess.check_output(['git', '-C', d, *args])
            git('init', '-q'); git('config', 'user.email', 'test@example.com'); git('config', 'user.name', 'Test')
            p = pathlib.Path(d); (p/'docs').mkdir(); f = p/'docs/a.md'; f.write_text('hello\n')
            git('add', '.'); git('commit', '-qm', 'base')
            def classify():
                return route.is_prose(git('diff', '--no-renames', '--name-status', '-z'), git('diff', '--no-renames', '--unified=1000000'))
            f.write_text('hello world\n'); self.assertTrue(classify())
            f.write_bytes(b'\0binary'); self.assertFalse(classify())
            f.write_text('```sh\n'); self.assertFalse(classify())
            f.write_text('<script>\n'); self.assertFalse(classify())
            f.write_text('Intro <details><summary>More</summary></details>\n'); self.assertFalse(classify())
            f.write_text('Intro <!-- comment -->\n'); self.assertFalse(classify())
            f.write_text('x < y\n'); self.assertFalse(classify())
            f.write_text('plain prose\n'); self.assertTrue(classify())
            f.write_text('    code\n'); self.assertFalse(classify())
            f.chmod(0o755); f.write_text('hello\n'); self.assertFalse(classify()); f.chmod(0o644)
            f.unlink(); self.assertFalse(classify())
            (p/'docs/b.md').write_text('hello\n'); git('add', '-A'); self.assertFalse(route.is_prose(git('diff','--cached','--no-renames','--name-status','-z'), git('diff','--cached','--no-renames','--unified=1000000')))
    def test_malformed(self):
        for diff in (b'', b'Binary files differ\n', b'+hello\n', b'diff --git a/docs/a.md b/docs/a.md\n'):
            self.assertFalse(route.is_prose(b'M\0docs/a.md\0', diff))
        self.assertFalse(route.is_prose(b'M\0docs/a.md\0M\0src/a.py\0', b''))

    def test_local_links(self):
        import os
        with tempfile.TemporaryDirectory() as d:
            old = os.getcwd()
            try:
                os.chdir(d)
                pathlib.Path('docs').mkdir()
                pathlib.Path('docs/target.md').write_text('# Heading\n')
                f = pathlib.Path('docs/a.md')
                paths = b'M\0docs/a.md\0'
                f.write_text('[target](target.md#heading) [self](#anchor) [web](https://example.com)\n')
                route.validate_links(paths)
                f.write_text('[broken](missing.md#anchor)\n')
                with self.assertRaises(ValueError): route.validate_links(paths)
                f.write_text('[reference][id]\n')
                with self.assertRaises(ValueError): route.validate_links(paths, syntax_only=True)
                for target in ('/guide', '%2Fguide'):
                    f.write_text(f'[guide]({target})\n')
                    for syntax_only in (True, False):
                        with self.subTest(target=target, syntax_only=syntax_only):
                            with self.assertRaises(ValueError):
                                route.validate_links(paths, syntax_only=syntax_only)
            finally:
                os.chdir(old)

    def test_public_extract_guards(self):
        text = pathlib.Path('.github/workflows/public-extract.yml').read_text()
        self.assertIn('name: finite offline CLI (${{ matrix.platform }})', text)
        self.assertIn('platform: Linux', text)
        self.assertIn('platform: macOS', text)
        self.assertIn("github.event.pull_request.head.repo.full_name != github.repository", text)
        self.assertIn("if: always() && steps.route.outputs.full != 'false'", text)
        self.assertIn('python3 "$RUNNER_TEMP/ci-doc-route.py" --validate', text)

if __name__ == '__main__': unittest.main()
