"""Execute deployment shell with synthetic installations and fake host services."""
import os
import io
from pathlib import Path
import shlex
import subprocess
import sys
import tarfile
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[3]
SCRIPT=ROOT/'deploy/gha/mimi-wire-lark-cards.sh'


class CardsDeployTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.target=self.root/'hermes';self.target.mkdir()
        self.file=self.target/'synthetic.py';self.file.write_text('before')
        self.bin=self.root/'bin';self.bin.mkdir();self.log=self.root/'calls'
        scripts={
            'id':'echo 0\n',
            'systemctl':'''echo "$*" >> "$CALLS"
case "$1" in
 show) printf 'User=synthetic\\nWorkingDirectory=%s\\nExecStart={ path=%s/venv/bin/python ; argv[]=%s/venv/bin/python -m gateway.run ; }\\n' "$FAKE_TARGET" "$FAKE_TARGET" "$FAKE_TARGET";;
 is-active) if [ "${FAIL_ACTIVE:-}" = "$3" ] && /usr/bin/grep -q "restart $3" "$CALLS"; then exit 1; fi;;
 restart) [ "${FAIL_RESTART:-}" != "$2" ];;
esac
''',
            'runuser':'echo "runuser $2" >> "$CALLS"\nshift 3\nexec "$@"\n',
            'python':'''echo "python $*" >> "$CALLS"
case "$*" in
 *--backup-dir*) cp "$FAKE_TARGET/synthetic.py" "$BKROOT/before";;
 *--restore-dir*) cp "$BKROOT/before" "$FAKE_TARGET/synthetic.py";;
 *--check*) exit 0;;
 *--verify-installed*) [ "${FAIL_VERIFY:-}" != 1 ];;
 *patch_hermes_feishu_ui.py*) echo after > "$FAKE_TARGET/synthetic.py";;
 *unittest*) echo 'Ran 12 tests'; if [ "${FAIL_TESTS:-}" = 1 ]; then echo 'FAILED (failures=1)'; exit 1; fi; echo OK;;
 *-*) cat >/dev/null; printf 'synthetic\\n%s\\n%s\\n' "$FAKE_TARGET" "$REAL_PYTHON";;
esac
''',
        }
        for name,code in scripts.items():
            p=self.bin/name;p.write_text('#!/bin/sh\n'+code);p.chmod(0o755)
        self.env=dict(os.environ,PATH=str(self.bin)+':'+os.environ['PATH'],CALLS=str(self.log),FAKE_TARGET=str(self.target),
            REAL_PYTHON=str(self.bin/'python'),BKROOT=str(self.root/'backups'),WIRE_CARDS_PYTHON=str(self.bin/'python'),
            WIRE_CARDS_SOURCE=str(ROOT),WIRE_CARDS_BACKUPS=str(self.root/'backups'),SRC_REV='a'*40,
            PYTHONDONTWRITEBYTECODE='1',PYTHONPATH='core:.')
        (self.root/'backups').mkdir()

    def run_script(self,**extra):
        return subprocess.run(['bash',str(SCRIPT)],cwd=ROOT,env=dict(self.env,**extra),text=True,capture_output=True)

    def test_happy_path_both_restarts_in_sequence_and_idempotent(self):
        for _ in range(2):
            result=self.run_script();self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        calls=self.log.read_text()
        self.assertLess(calls.index('restart hermes-gateway-7944f2ae.service'),calls.index('restart assisthub-school.service'))
        self.assertIn('runuser synthetic',calls);self.assertIn('--verify-installed',calls)
        self.assertIn('unittest',calls);self.assertIn('estimated',result.stdout)
        self.assertNotIn('assisthub-core.service',calls);self.assertNotIn('send_message',calls)

    def test_failure_after_second_restart_restores_and_restarts_both(self):
        result=self.run_script(FAIL_ACTIVE='assisthub-school.service')
        self.assertNotEqual(result.returncode,0);self.assertEqual(self.file.read_text(),'before')
        self.assertIn('--restore-dir',self.log.read_text())
        for unit in ('hermes-gateway-7944f2ae.service','assisthub-school.service'):
            self.assertEqual(self.log.read_text().count('restart '+unit),2)

    def test_regression_failure_restores_without_restart(self):
        result=self.run_script(FAIL_TESTS='1')
        self.assertNotEqual(result.returncode,0);self.assertEqual(self.file.read_text(),'before')
        self.assertNotIn('restart',self.log.read_text())

    def test_first_restart_failure_rolls_back_both_shared_consumers(self):
        result=self.run_script(FAIL_RESTART='hermes-gateway-7944f2ae.service')
        self.assertNotEqual(result.returncode,0);self.assertEqual(self.file.read_text(),'before')
        self.assertIn('restart assisthub-school.service',self.log.read_text())
        self.assertIn('ROLLBACK incomplete',result.stdout)


class RegressionReceiptTests(unittest.TestCase):
    def test_real_gate_rejects_zero_skips_and_failure(self):
        import re,sys
        from unittest.mock import patch
        code=re.search(r"<<'PYTESTS'\n(.*?)\nPYTESTS",SCRIPT.read_text(),re.S)[1]
        for text,valid in [('Ran 12 tests in 1s\nOK\n',True),
                           ('Ran 0 tests in 0s\nOK\n',False),
                           ('Ran 12 tests in 1s\nOK (skipped=1)\n',False),
                           ('Ran 12 tests in 1s\nFAILED (failures=1)\n',False)]:
            with self.subTest(text=text),patch.object(sys,'argv',['-','synthetic-log']),patch.object(Path,'read_text',return_value=text):
                if valid:exec(compile(code,'receipt-gate','exec'),{})
                else:
                    with self.assertRaises(SystemExit):exec(compile(code,'receipt-gate','exec'),{})


class ArchiveStageTests(unittest.TestCase):
    """Run the real shell preflight/staging with synthetic archives, no services."""

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=SCRIPT.parent/'tests')
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.source=self.root/'releases'/'synthetic-lark-cards'
        self.archive=self.root/'source.tgz'
        self.bin=self.root/'bin';self.bin.mkdir()
        fake_id=self.bin/'id';fake_id.write_text('#!/bin/sh\necho 0\n');fake_id.chmod(0o755)
        boundary='\nfor unit in "${UNITS[@]}"; do\n  shown='
        self.assertIn(boundary,SCRIPT.read_text())
        self.stage=SCRIPT.read_text().split(boundary,1)[0].replace(
            'SOURCE=/opt/assisthub-school/releases/$SRC_REV-lark-cards',
            'SOURCE='+shlex.quote(str(self.source)))

    def write_archive(self,entries=()):
        with tarfile.open(self.archive,'w:gz') as archive:
            for name,kind in [('deploy/hermes/patch_hermes_feishu_ui.py',tarfile.REGTYPE),
                              ('adapters/synthetic.txt',tarfile.REGTYPE),
                              ('core/synthetic.txt',tarfile.REGTYPE),
                              ('attendance/synthetic.txt',tarfile.REGTYPE),*entries]:
                member=tarfile.TarInfo(name);member.type=kind
                if kind in (tarfile.SYMTYPE,tarfile.LNKTYPE):member.linkname='synthetic-target'
                content=b'synthetic fixture\n'
                if member.isfile():member.size=len(content)
                archive.addfile(member,io.BytesIO(content) if member.isfile() else None)

    def run_stage(self,**extra):
        env=dict(os.environ,PATH=str(self.bin)+':'+os.environ['PATH'],
                 WIRE_CARDS_PYTHON=sys.executable,WIRE_CARDS_SOURCE='',
                 WIRE_CARDS_BACKUPS=str(self.root/'backups'),SRC_REV='a'*40,
                 SRC_TGZ=str(self.archive),PYTHONDONTWRITEBYTECODE='1',PYTHONPATH='core:.')
        return subprocess.run(['bash'],input=self.stage,cwd=ROOT,env=dict(env,**extra),
                              text=True,capture_output=True)

    def test_outside_links_pass_and_are_not_unpacked(self):
        self.write_archive([('vps/opt-assisthub/intelligence-production/current',tarfile.SYMTYPE),
                            ('vps/opt-assisthub/intelligence-v2/current',tarfile.LNKTYPE),
                            ('deployment/current',tarfile.SYMTYPE),
                            ('docs/synthetic-device',tarfile.CHRTYPE)])
        result=self.run_stage()
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertEqual({str(p.relative_to(self.source)) for p in self.source.rglob('*') if p.is_file()},
                         {'deploy/hermes/patch_hermes_feishu_ui.py','adapters/synthetic.txt',
                          'core/synthetic.txt','attendance/synthetic.txt'})
        for excluded in ('vps','deployment','docs'):
            self.assertFalse((self.source/excluded).exists())

    def test_inside_links_and_special_files_abort_and_cleanup(self):
        for prefix in ('deploy','adapters','core','attendance'):
            for kind in (tarfile.SYMTYPE,tarfile.LNKTYPE,tarfile.CHRTYPE,tarfile.BLKTYPE,tarfile.FIFOTYPE):
                with self.subTest(prefix=prefix,kind=kind):
                    self.write_archive([(prefix+'/unsafe',kind)])
                    result=self.run_stage()
                    self.assertNotEqual(result.returncode,0)
                    self.assertIn('ABORT unsafe source archive',result.stderr)
                    self.assertFalse(self.source.exists())

    def test_absolute_and_parent_paths_abort_anywhere_and_cleanup(self):
        for name in ('/core/unsafe','/docs/unsafe','core/../unsafe','docs/../unsafe','../unsafe'):
            with self.subTest(name=name):
                self.write_archive([(name,tarfile.REGTYPE)])
                result=self.run_stage()
                self.assertNotEqual(result.returncode,0)
                self.assertIn('ABORT unsafe source archive',result.stderr)
                self.assertFalse(self.source.exists())

    def test_corrupt_archive_cleans_created_directory(self):
        self.archive.write_bytes(b'synthetic invalid archive')
        result=self.run_stage()
        self.assertNotEqual(result.returncode,0)
        self.assertIn('ReadError',result.stderr)
        self.assertFalse(self.source.exists())

    def test_partial_extraction_failure_cleans_created_directory(self):
        self.write_archive([('core/blocker',tarfile.REGTYPE),('core/blocker/child',tarfile.REGTYPE)])
        result=self.run_stage()
        self.assertNotEqual(result.returncode,0)
        self.assertRegex(result.stderr,r'NotADirectoryError|FileExistsError')
        self.assertFalse(self.source.exists())

    def test_existing_directory_is_preserved(self):
        self.write_archive()
        self.source.mkdir(parents=True)
        sentinel=self.source/'retained';sentinel.write_text('before')
        result=self.run_stage()
        self.assertNotEqual(result.returncode,0)
        self.assertEqual(sentinel.read_text(),'before')
        self.assertEqual(list(self.source.iterdir()),[sentinel])

    def test_existing_dangling_symlink_is_preserved(self):
        self.write_archive()
        self.source.parent.mkdir()
        self.source.symlink_to(self.root/'missing')
        result=self.run_stage()
        self.assertNotEqual(result.returncode,0)
        self.assertTrue(self.source.is_symlink())

    def test_supplied_source_is_preserved_on_preflight_failure(self):
        self.source.mkdir(parents=True)
        sentinel=self.source/'retained';sentinel.write_text('before')
        result=self.run_stage(WIRE_CARDS_SOURCE=str(self.source))
        self.assertNotEqual(result.returncode,0)
        self.assertEqual(sentinel.read_text(),'before')
