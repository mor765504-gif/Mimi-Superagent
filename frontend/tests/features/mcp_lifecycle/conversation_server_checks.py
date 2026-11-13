"""Existing U01/U02 admission assertions with current auto-migrated Core Store."""
import os,sys,tempfile,unittest
from pathlib import Path
ui=Path(__file__).resolve().parents[3];backend=Path(os.environ.get('UI26_BACKEND',ui.parent/'backend')).resolve();sys.path[:0]=[str(ui/'tests/features/groups'),str(ui),str(backend),str(backend/'core')]
import test_adapter as support
from test_u01_consumer import ConsumerTests
class CurrentConsumerTests(ConsumerTests):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name);self.store=support.Store(self.path/'core.db',self.path/'blobs');self.core=support.GroupsService(self.store);self.hermes=support.HermesFixture()
  self.app=support.App(root=ui,services={'groups':{'core':self.core,'seats':lambda identity:support.REGISTRY}},transport=self.hermes);self.identity=support.AUTH;self.app.set_auth_provider(lambda request:self.identity);support.register(self.app)
if __name__=='__main__':unittest.main(defaultTest='CurrentConsumerTests')
