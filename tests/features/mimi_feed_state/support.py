"""Test-only I0/U06 overlays. Product modules and shared files remain untouched."""
import importlib.util
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
I0 = ROOT.parent/'I0'
U06 = ROOT.parent/'U06'
BACKEND = ROOT/'.local/backend'
sys.path[:0] = [str(ROOT), str(I0), str(BACKEND/'core'), str(BACKEND)]
from server.app import App, Request, create_server
from server.shared.transport import ApiError
from assisthub_core.store import Store
from server.features.mimi_feed_state.feature import register


def load_source():
    # Use existing local parser/cache plus the read-only direct U06 producer leaf.
    import adapters.ai_daily
    adapters.ai_daily.__path__.append(str(U06/'.local/backend/adapters/ai_daily'))
    from adapters.ai_daily.ui26_feed import configured_service
    return configured_service({'UI26_AI_DAILY_FEED_FILE': str(U06/'.local/backend/adapters/ai_daily/fixtures/feed_sample.xml')})


def make_host(directory):
    store = Store(Path(directory)/'core.db', Path(directory)/'blobs')
    store.conn.executescript((BACKEND/'core/assisthub_core/ui26_schema_mimi_feed_state.sql').read_text())
    source = load_source()
    app = App(root=I0, services={'core_store': store, 'mimi_feed_source': source})
    app.set_auth_provider(lambda request: {'authenticated': True, 'principal': 'u24-isolated-fixture',
                                         'profile': None, 'allowed_sessions': [], 'allowed_seats': []})
    register(app)
    spec = importlib.util.spec_from_file_location('u24_test_u06_feature', U06/'server/features/mimi_feed_source/feature.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.register(app)
    app.features = ['mimi_feed_source', 'mimi_feed_state']
    return app, store, source
