"""Actual I0/U09 HTTP + ShareIntake, synthetic source/analysis/senders only."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
from isolated_host import IsolatedHost, AUTH, CANDIDATE, I0, BACKEND, register, App
from adapters.multimodal.ui26_materials import ShareIntakeMaterials
from adapters.share_intake.cache import SnapshotStore
from adapters.tests.test_share_intake_apply import (
    LocalCore, FakeLark, FakeChat, FIXTURE_REPLY, share_intake, NOW, SECRET, PAGE)


class IsolatedLinksHost(IsolatedHost):
    def __init__(self, port=18390):
        super().__init__(port)
        self.auth = dict(AUTH, allowed_sessions=['session-a', 'session-b'])
        # IsolatedHost already registered the fixture provider; configure that
        # fixture directly rather than registering a second product provider.
        self.app.auth_provider = lambda request: dict(self.auth)
        root = self.root / 'links'
        root.mkdir()
        self.link_core = LocalCore(root)
        self.sender_a, self.sender_b = FakeLark(), FakeLark()
        self.link_service = share_intake(SnapshotStore(root / 'snapshots'), SECRET,
            'http://127.0.0.1:18390', self.link_core, chat=FakeChat(FIXTURE_REPLY),
            channels={'secretary': (self.sender_a, 'fixture-chat-a'),
                      'link': (self.sender_b, 'fixture-chat-b')},
            fetch=lambda *args: PAGE, now=lambda: NOW)
        self.bridge = ShareIntakeMaterials(self.link_service, bindings={
            (AUTH['principal'], AUTH['profile'], 'session-a'): 'secretary',
            (AUTH['principal'], AUTH['profile'], 'session-b'): 'link'})
        self.app.services['attachment_links'] = self.bridge

    def close(self):
        self.link_core.store.close()
        super().close()

    def evidence(self):
        sources={}
        for name,module in list(sys.modules.items()):
            file=getattr(module,'__file__',None)
            if not file:
                continue
            file=Path(file).resolve()
            if file.is_file() and (BACKEND in file.parents or
                    name.startswith(('server.features.attachments','server.shared.materials','server.app','server.auth','server.shared.transport'))):
                sources[name]=dict(path=str(file),sha256=hashlib.sha256(file.read_bytes()).hexdigest())
        if CANDIDATE:
            assert Path(sys.modules[App.__module__].__file__).resolve()==I0/'server/app.py'
            assert Path(sys.modules[register.__module__].__file__).resolve()==I0/'server/features/attachments/feature.py'
            assert Path(sys.modules[ShareIntakeMaterials.__module__].__file__).resolve()==BACKEND/'adapters/multimodal/ui26_materials.py'
            assert all(BACKEND in Path(row['path']).parents for name,row in sources.items()
                       if name.startswith(('adapters.','assisthub_core.')))
        return dict(candidate_root=str(I0) if CANDIDATE else None,backend_root=str(BACKEND),
                    static_root=str(self.app.root),source_overlay=False if CANDIDATE else 'legacy_leaf_shell_registry',
                    bootstrap=dict(app_fixture=self.app.fixture,
                        mode='normal_without_demo_domain_records' if CANDIDATE else 'legacy_leaf_fixture'),
                    schema_initialization=self.schema_initialization,sources=sources,
                    fixture_inputs=dict(auth=self.auth,source_url='https://chatgpt.com/share/68d1c492-1540-8006-aa29-ee2e0a831385',
                        page_sha256=hashlib.sha256(PAGE.encode() if isinstance(PAGE,str) else PAGE).hexdigest(),
                        analysis_sha256=hashlib.sha256(json.dumps(FIXTURE_REPLY,sort_keys=True).encode()).hexdigest(),
                        clock=NOW.isoformat(),senders='FakeLark in-memory only',analysis='FakeChat fixed reply',
                        channels=['secretary:fixture-chat-a','link:fixture-chat-b']))


if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--port',type=int,choices=[18390],default=18390)
    parser.add_argument('--evidence',type=Path)
    args=parser.parse_args()
    if Path('/Users/run176504/.control-plane/failover/STOP_REQUESTED').exists():
        raise SystemExit('STOP_REQUESTED')
    host = IsolatedLinksHost(args.port)
    if args.evidence:
        with args.evidence.open('x') as output:
            json.dump(host.evidence(),output,indent=2)
            output.write('\n')
    print('FIXTURE source/analysis/senders/auth; REAL I0/U09/ShareIntake/Core on 18390', flush=True)
    try:
        host.server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        host.close()
