"""Optional local viewer smoke (not mandatory CI). Install pdfplumber explicitly in the test venv.
Reuses existing generated-PDF/actual App viewer ports; requires MCP_OUT and portable Chrome.
"""
import os,sys,importlib.util,inspect
from pathlib import Path
if not os.environ.get('MCP_OUT'):raise ValueError('Viewer fixture requires explicit MCP_OUT')
try:import pdfplumber
except ImportError:raise RuntimeError('Optional local viewer requires pdfplumber; install it in your test venv explicitly') from None
ui=Path(os.environ.get('MCP_UI_ROOT',Path(__file__).resolve().parents[3])).resolve();os.environ['D03_UI_ROOT']=str(ui);sys.path.insert(0,str(ui))
p=ui/'tests/features/enterprise_finance/server/test_original_viewer.py';spec=importlib.util.spec_from_file_location('viewer_original',p);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
source=inspect.getsource(m.browser_fixture).replace("root/'work/d03/I-U/epoch7/viewer107'", "root.parent/'.local/mcp-lifecycle-viewer'").replace("str(root/'tests/features/enterprise_finance/original_viewer.test.mjs'),'--browser'", "str(root/'tests/features/mcp_lifecycle/viewer-browser.mjs'),'--browser'")
source=source.replace("for name in ('viewer-before.png',", "for name in ('viewer.png','viewer-lifecycle.json','viewer-before.png',")
exec(compile(source,str(p),'exec'),m.__dict__);m.browser_fixture()
