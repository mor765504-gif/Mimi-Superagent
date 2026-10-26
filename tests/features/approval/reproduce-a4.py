import ast,json
from pathlib import Path
p=Path(__file__).resolve().parents[3]
api=(p.parent/'sources/hermes-api_server.py').read_text()
tree=ast.parse(api)
cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='APIServerAdapter')
for name in ('_handle_session_chat_stream','_run_agent'):
 node=next(n for n in cls.body if getattr(n,'name',None)==name)
 calls=[ast.unparse(n.func) for n in ast.walk(node) if isinstance(n,ast.Call)]
 print(json.dumps({'method':name,'calls':calls,'source_line':node.lineno}))
ui=(p/'web/features/approval/feature.js').read_text()
assert 'if(!m.ask)continue' not in ui, 'Actual Core records cannot mount without demo m.ask records'
