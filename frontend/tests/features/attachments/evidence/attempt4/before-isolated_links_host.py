"""Actual I0/U09 HTTP + ShareIntake, synthetic source/analysis/senders only."""
from isolated_host import IsolatedHost, AUTH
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


if __name__ == '__main__':
    host = IsolatedLinksHost()
    print('FIXTURE source/analysis/senders/auth; REAL I0/U09/ShareIntake/Core on 18390', flush=True)
    try:
        host.server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        host.close()
