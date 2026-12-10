"""First-run local setup hosted on the existing frontend HTTP server."""
import hmac
import json
import os
import stat
import secrets
from http.cookies import SimpleCookie
from pathlib import Path

from .mimi_onboarding import Onboarding

PAGE = '''<!doctype html><html lang="zh"><head><meta charset="utf-8"><title>秘秘设置 / Mimi Setup</title><meta name="viewport" content="width=device-width,initial-scale=1"><style>body{font:16px system-ui;background:#F2F3F7;color:#1C1F25}main{max-width:36rem;margin:4rem auto;background:#fff;padding:2rem;border-radius:1.25rem;box-shadow:0 8px 28px rgba(15,23,42,.08)}label{display:block;margin:1rem 0}input{display:block;box-sizing:border-box;width:100%;padding:.7rem;border:1px solid rgba(15,23,42,.15);border-radius:.75rem}button{padding:.7rem 1.1rem;border:0;border-radius:999px;background:#5C7CF6;color:#fff;font-weight:600;cursor:pointer}#message{white-space:pre-wrap}.notice{margin-top:1.5rem;font-size:.82rem;color:#5A606B;line-height:1.5}</style></head><body><main><h1>秘秘 · Mimi</h1><p>首次设置 / First-time setup</p><form id="login"><label>本地密码 / Local password<input id="password" type="password" autocomplete="current-password" required></label><button>登录 / Sign in</button></form><form id="setup" hidden><label>服务商 / Provider (deepseek, openai, openrouter, anthropic, google, openai-codex)<input name="provider" value="deepseek" required></label><label>模型 / Model<input name="model" value="deepseek-flash" required></label><label id="cred-wrap">API 密钥 / API key (openai-codex OAuth 留空)<input name="credential" type="password" autocomplete="off"></label><label>工作区绝对路径 / Workspace absolute path<input name="workspace" required></label><button>保存配置 / Save configuration</button></form><p id="message" role="status"></p><p class="notice">此为测试版，部分功能仅供预览。AI 生成的信息需要结合实际情况进行甄别，重要内容请参考可靠来源进一步核实。</p></main><script>
const msg=document.querySelector('#message');
async function send(path,data){return fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});}
document.querySelector('#login').onsubmit=async e=>{e.preventDefault();let r=await send('/api/setup/login',{password:document.querySelector('#password').value});document.querySelector('#password').value='';if(r.ok){e.target.hidden=true;document.querySelector('#setup').hidden=false;msg.textContent='';}else msg.textContent='密码错误或请求被拒绝 / Incorrect password or request rejected';};
document.querySelector('#setup').onsubmit=async e=>{e.preventDefault();let form=e.target;let data=Object.fromEntries(new FormData(form));if((data.provider||'').trim().toLowerCase()==='openai-codex'){data.auth_mode='oauth';data.credential='';}let r=await send('/api/setup/configure',data);form.elements.credential.value='';let result=await r.json();if(r.ok){form.hidden=true;msg.textContent='配置已保存。请重新打开秘秘以完成启动。\\nConfiguration saved. Relaunch Mimi to finish startup.';}else msg.textContent=result.message||'保存失败，请检查输入后重试 / Could not save settings; check inputs and retry.';};
</script></body></html>'''.encode('utf-8')


def create_setup_server(state_root, config_path, port):
    from server.app import App, Response, create_server
    from server.shared.transport import ApiError

    onboarding = Onboarding(state_root, config_path)
    password_path = Path(state_root) / 'authority' / 'local-password'
    info = password_path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError('private_local_password_required')
    password = password_path.read_text().strip()
    if not password:
        raise ValueError('local_password_missing')
    session = secrets.token_urlsafe(32)

    class SetupApp(App):
        def handle(self, request):
            host = request.headers.get('Host', '')
            if request.method != 'POST' or request.headers.get('Origin') != 'http://' + host:
                raise ApiError(403, 'INVALID_ORIGIN', 'Same-origin POST required')
            if request.path == '/api/setup/login':
                value = request.json
                if not isinstance(value, dict) or set(value) != {'password'} or not isinstance(value['password'], str) or not hmac.compare_digest(value['password'].encode('utf-8'), password.encode('utf-8')):
                    raise ApiError(401, 'LOGIN_FAILED', 'Incorrect local password')
                return 200, Response(b'{"ok":true}', 'application/json', 200,
                    {'Set-Cookie': 'mimi_setup=' + session + '; Path=/; HttpOnly; SameSite=Strict'})
            if request.path != '/api/setup/configure':
                raise ApiError(404, 'NOT_FOUND', 'Not found')
            cookie = SimpleCookie()
            try:
                cookie.load(request.headers.get('Cookie', ''))
                token = cookie['mimi_setup'].value if 'mimi_setup' in cookie else ''
            except Exception:
                token = ''
            if not hmac.compare_digest(token.encode('utf-8'), session.encode('utf-8')):
                raise ApiError(401, 'AUTH_REQUIRED', 'Sign in first')
            try:
                onboarding.configure(request.json)
            except (ValueError, OSError) as error:
                code = str(error) if isinstance(error, ValueError) else 'workspace_or_storage_error'
                messages = {
                    'configuration_already_started': '配置已完成，请重新启动 / Configuration already saved; relaunch Mimi.',
                    'workspace_must_be_directory': '工作区必须是目录 / Workspace must be a directory.',
                    'codex_oauth_login_required': '未检测到有效的 Codex 官方登录会话，请先完成官方登录后重试 / No active Codex official OAuth session detected; sign in with Codex first.',
                    'codex_oauth_session_expired': 'Codex 官方登录会话已过期，请重新登录后重试 / Codex official OAuth session expired; sign in again.',
                    'codex_oauth_session_invalid': '本地 Codex 认证文件无法解析，请重新进行官方登录 / Local Codex auth file is invalid; sign in again.',
                    'oauth_provider_forbids_api_key_credential': 'openai-codex 使用官方 OAuth 会话，无需填写 API 密钥 / openai-codex uses official OAuth and does not accept an API key.',
                }
                return 400, {'message': messages.get(code, '请检查所有字段及工作区路径，然后重试 / Check all fields and workspace path, then retry.')}
            return 200, {'configured': True, 'runtime_ready': False, 'next': 'relaunch'}

    app = SetupApp()
    app.max_body_bytes = 32768
    server = create_server(app, port)
    base = server.RequestHandlerClass
    class SetupHandler(base):
        def do_GET(self):
            host = self.headers.get('Host', '')
            origin = self.headers.get('Origin')
            if host not in ('127.0.0.1:' + str(self.server.server_port), 'localhost:' + str(self.server.server_port)) or (origin and origin != 'http://' + host):
                self.send_bytes(403, b'Forbidden', 'text/plain')
            elif self.path in ('/', '/login'):
                self.send_bytes(200, PAGE, 'text/html; charset=utf-8')
            else:
                self.send_bytes(404, b'Not found', 'text/plain')
        def log_message(self, format, *args):
            pass
    server.RequestHandlerClass = SetupHandler
    return server
